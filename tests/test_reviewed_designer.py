"""Drive the scripted designer through the real A2A reviewer and MCP server, in process."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session

from app import main
from app.agents import review_client, reviewer
from app.agents.designer import run_designer, scripted_model
from app.tools import mcp_server, protocol, retrieval
from app.workflow.workspace import Workspace, solve_frozen

REQUEST = "Make a maze where I must collect the key before reaching the exit."
PASSAGES = [
    {"id": "door-01", "source": "rulebook/game.md",
     "text": "The player may enter the door only while holding the key."},
    {"id": "win-01", "source": "rulebook/game.md",
     "text": "Entering the exit ends the game immediately, even if the inventory is empty."},
]
UNUSED_PORT = "http://127.0.0.1:9"


def in_memory_session():
    """The real MCP server and client, connected by memory streams instead of HTTP."""
    return create_connected_server_and_client_session(mcp_server.mcp)


def local_reviewer(**options):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=reviewer.app), **options)


class ReviewedDesignTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.run = Workspace(root / "workspaces", REQUEST, "scripted", reviewed=True)
        for patcher in (
            patch.object(mcp_server, "ROOT", root),
            patch.object(main, "ROOT", root),
            patch.object(retrieval, "search_rules", return_value=PASSAGES),
            patch.object(protocol, "mcp_session", new=in_memory_session),
            patch.object(review_client, "AsyncClient", side_effect=local_reviewer),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def design(self):
        run_designer(self.run, scripted_model(reviewed=True, request=REQUEST), reviewed=True)
        return self.run.snapshot()

    def test_trace_joins_rule_task_tool_call_and_designer_response(self):
        data = self.design()
        self.assertEqual(data["status"], "tested_candidate", data["events"][-1])
        events = data["events"]
        search = events[0]
        self.assertEqual(search["action"], "search_rules")
        self.assertEqual(search["query"], REQUEST)
        self.assertEqual(search["passages"][0]["id"], "door-01")
        task_ids = set()
        for version, verdict, witness, decision in (
            ("v001", "fail", "keyless_route", "revise"),
            ("v002", "pass", "key_route", "tested_candidate"),
        ):
            with self.subTest(version=version):
                draft, assignment, call, artifact, response = [e for e in events if e.get("version") == version]
                self.assertEqual([e["action"] for e in (draft, assignment, call, artifact, response)],
                                 ["submit_draft", "review_assignment", "review_tool", "review_artifact", decision])
                digest = draft["sha256"]
                for hop in (assignment, call["arguments"], call["result"], artifact, response):
                    self.assertEqual(hop["sha256"], digest)
                self.assertEqual(assignment["rule_ids"], ["door-01", "win-01"])
                self.assertEqual(artifact["rule_ids"], assignment["rule_ids"])
                self.assertEqual(call["task_id"], artifact["task_id"])
                self.assertEqual(response["task_id"], artifact["task_id"])
                task_ids.add(artifact["task_id"])
                self.assertEqual(artifact["verdict"], verdict)
                self.assertIn(" ".join(call["result"][witness]), artifact["explanation"])
                report = json.loads((self.run.path / "reports" / f"{version}.json").read_bytes())
                self.assertEqual(report, call["result"])
        self.assertEqual(len(task_ids), 2)

    def test_reviewed_run_through_the_api_reopens_with_its_options(self):
        with TestClient(main.app) as client:
            response = client.post("/api/runs", json={"mode": "scripted", "request": REQUEST, "reviewed": True})
            self.assertEqual(response.status_code, 202)
            data = client.get(f"/api/runs/{response.json()['run_id']}").json()
        self.assertEqual(data["status"], "tested_candidate", data["events"][-1])
        self.assertIs(data["reviewed"], True)
        self.assertEqual([e["action"] for e in data["events"]].count("review_artifact"), 2)
        self.assertIs(self.run.snapshot()["reviewed"], True)

    def test_tampered_draft_fails_the_review_visibly(self):
        submit = self.run.submit

        def tamper(rows, reason):
            reference = submit(rows, reason)
            valid = json.loads((Path(__file__).parents[1] / "fixtures/valid.json").read_bytes())["rows"]
            (self.run.path / "drafts" / f"{reference['version']}.json").write_text(json.dumps({"rows": valid}))
            return reference

        with patch.object(self.run, "submit", side_effect=tamper):
            data = self.design()
        self.assertEqual(data["status"], "failed")
        self.assertRegex(data["events"][-1]["reason"], r"A2A review of v001 failed: .*digest")
        self.assertFalse(any(e["action"] == "review_artifact" for e in data["events"]))
        self.assertEqual(list((self.run.path / "reports").iterdir()), [])

    def test_unavailable_reviewer_solver_fails_the_review_visibly(self):
        # ProtocolErrorTests shows the real client raises this when the MCP server is down.
        offline = AsyncMock(side_effect=httpx.ConnectError("All connection attempts failed"))
        with patch.object(reviewer, "call_tool", new=offline):
            data = self.design()
        self.assertEqual(data["status"], "failed")
        self.assertRegex(data["events"][-1]["reason"],
                         r"^A2A review of v001 failed: A2A task \S+ failed: All connection attempts failed$")
        self.assertEqual(list((self.run.path / "reports").iterdir()), [])

    def test_unavailable_reviewer_fails_the_run_visibly(self):
        with patch.object(review_client, "AsyncClient", new=httpx.AsyncClient), \
             patch.dict(os.environ, {"LAB_REVIEWER_URL": UNUSED_PORT}):
            data = self.design()
        self.assertEqual(data["status"], "failed")
        self.assertRegex(data["events"][-1]["reason"], r"A2A review of v001 failed: .*agent card")
        self.assertEqual(list((self.run.path / "reports").iterdir()), [])

    def test_failed_rule_search_stops_before_drafting(self):
        with patch("app.tools.protocol.call_tool", new=AsyncMock(side_effect=RuntimeError("MCP offline"))):
            data = self.design()
        self.assertEqual(data["status"], "failed")
        self.assertEqual(self.run.attempt, 0)
        self.assertEqual(data["events"][-1]["reason"], "MCP search_rules failed: MCP offline")

    def test_solver_rejects_digest_change(self):
        self.run.plan("Divide the board.")
        ref = self.run.submit([".K#..", "..#.#", "P.D.E", "..#..", "....."], "Add a door")
        with self.assertRaisesRegex(ValueError, "digest"):
            solve_frozen(self.run.path, ref["version"], "0" * 64)


class ProtocolErrorTests(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_tool_errors_carry_the_server_reason(self):
        with patch.object(protocol, "mcp_session", new=in_memory_session),              self.assertRaisesRegex(RuntimeError, "^MCP solve_level returned an error: .*Unknown draft version"):
            await protocol.call_tool("solve_level", {"run_id": "a" * 32, "version": "v009", "sha256": "0" * 64})

    async def test_unreachable_mcp_server_reports_the_transport_error(self):
        with patch.dict(os.environ, {"LAB_MCP_URL": UNUSED_PORT + "/mcp"}), \
             self.assertRaises(httpx.ConnectError):
            await protocol.call_tool("solve_level", {})

    def test_describe_unwraps_task_groups_and_blank_errors(self):
        group = ExceptionGroup("unhandled errors in a TaskGroup", [httpx.ConnectError("refused")])
        self.assertEqual(protocol.describe(group), "refused")
        self.assertEqual(protocol.describe(TimeoutError()), "TimeoutError")
        self.assertEqual(len(protocol.describe(ValueError("x" * 500))), 300)
