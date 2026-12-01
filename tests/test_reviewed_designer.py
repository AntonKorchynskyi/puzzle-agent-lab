"""Drive reviewed design rounds through the real A2A reviewer and MCP server, in process."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from mcp.shared.memory import create_connected_server_and_client_session

from app.agents import designer, review_client, reviewer
from app.agents.designer import DEMO_REQUEST, SCRIPTS, design_round
from app.tools import mcp_server, protocol, retrieval
from app.workflow.graph import delegate_playtest
from app.workflow.workspace import RunFiles, solve_frozen
from tests.workflow_support import WorkflowCase, requires_database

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


class LocalServices:
    """Serve MCP tools and the A2A reviewer in process for the files under ``root/workspaces``."""

    def use_local_services(self, root: Path):
        for patcher in (
            patch.object(mcp_server, "ROOT", root),
            patch.object(retrieval, "search_rules", return_value={"passages": PASSAGES, "calls": []}),
            patch.object(protocol, "mcp_session", new=in_memory_session),
            patch.object(review_client, "AsyncClient", side_effect=local_reviewer),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)


class ReviewedRoundTests(LocalServices, unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.use_local_services(root)
        self.run_id = "a" * 32
        self.files = RunFiles.create(root / "workspaces", self.run_id, {"request": DEMO_REQUEST})
        self.state = {"run_id": self.run_id, "request": DEMO_REQUEST, "mode": "scripted", "script": "repair",
                      "reviewed": True, "messages": [], "rule_ids": [], "attempt": 0, "feedback": None}

    def first_draft(self):
        update = design_round(self.files, self.state)
        return {**self.state, **update, "attempt": 1}

    def test_rule_search_comes_first_and_the_reviewer_returns_the_keyless_route(self):
        state = self.first_draft()
        self.assertEqual(state["rule_ids"], ["door-01", "win-01"])
        evidence, artifact = delegate_playtest(self.files, state)
        events = [e for e in self.files.events() if e["action"] != "call"]
        self.assertEqual([e["action"] for e in events], [
            "search_rules", "save_plan", "submit_draft", "review_assignment", "review_tool", "review_artifact"])
        search, _, draft, assignment, call, result = events
        self.assertEqual(search["query"], DEMO_REQUEST)
        digest = draft["sha256"]
        for hop in (assignment, call["arguments"], call["result"], result, evidence):
            self.assertEqual(hop["sha256"], digest)
        self.assertEqual((assignment["rule_ids"], result["rule_ids"]), (["door-01", "win-01"],) * 2)
        self.assertEqual(call["task_id"], result["task_id"])
        self.assertEqual(artifact["verdict"], "fail")
        self.assertIn(" ".join(evidence["keyless_route"]), artifact["explanation"])
        self.assertEqual(evidence, json.loads(json.dumps(solve_frozen(self.files.path, "v001", digest))))

    def test_tampered_draft_fails_the_review_visibly(self):
        state = self.first_draft()
        (self.files.path / "drafts/v001.json").write_text(json.dumps({"rows": SCRIPTS["repair"][1][0]}))
        with self.assertRaisesRegex(designer.ServiceFailure, r"^A2A review of v001 failed: .*Draft digest mismatch"):
            delegate_playtest(self.files, state)
        self.assertNotIn("review_artifact", [e["action"] for e in self.files.events()])

    def test_unavailable_reviewer_solver_fails_the_review_visibly(self):
        state = self.first_draft()
        # ProtocolErrorTests shows the real client raises this when the MCP server is down.
        offline = AsyncMock(side_effect=httpx.ConnectError("All connection attempts failed"))
        with patch.object(reviewer, "call_tool", new=offline), \
             self.assertRaisesRegex(designer.ServiceFailure,
                                    r"^A2A review of v001 failed: A2A task \S+ failed: All connection attempts failed$"):
            delegate_playtest(self.files, state)

    def test_unavailable_reviewer_fails_visibly(self):
        state = self.first_draft()
        with patch.object(review_client, "AsyncClient", new=httpx.AsyncClient), \
             patch.dict(os.environ, {"LAB_REVIEWER_URL": UNUSED_PORT}), \
             self.assertRaisesRegex(designer.ServiceFailure, r"^A2A review of v001 failed: .*agent card"):
            delegate_playtest(self.files, state)

    def test_failed_rule_search_stops_before_drafting(self):
        with patch.object(protocol, "call_tool", new=AsyncMock(side_effect=RuntimeError("MCP offline"))), \
             self.assertRaisesRegex(designer.ServiceFailure, "^MCP search_rules failed: MCP offline$"):
            design_round(self.files, self.state)
        self.assertFalse(any((self.files.path / "drafts").iterdir()))


@requires_database
class ReviewedWorkflowTests(LocalServices, WorkflowCase):
    workspace_folder = "workspaces"

    def setUp(self):
        super().setUp()
        self.use_local_services(self.root)

    def test_trace_joins_rule_task_tool_call_and_designer_response(self):
        run_id = self.start(reviewed=True)
        data = self.runner.view(run_id)
        self.assertEqual(data["status"], "awaiting_review", data["events"][-1])
        events = [e for e in data["events"] if e["action"] != "call"]
        self.assertEqual(events[0]["passages"][0]["id"], "door-01")
        task_ids = set()
        for version, verdict, decision in (("v001", "fail", "revise"), ("v002", "pass", "tested_candidate")):
            with self.subTest(version=version):
                draft, assignment, call, artifact, response = [e for e in events if e.get("version") == version]
                self.assertEqual([e["action"] for e in (draft, assignment, call, artifact, response)],
                                 ["submit_draft", "review_assignment", "review_tool", "review_artifact", decision])
                for hop in (assignment, call["arguments"], call["result"], artifact, response):
                    self.assertEqual(hop["sha256"], draft["sha256"])
                self.assertEqual(assignment["rule_ids"], ["door-01", "win-01"])
                self.assertEqual({call["task_id"], artifact["task_id"], response["task_id"]}, {artifact["task_id"]})
                task_ids.add(artifact["task_id"])
                self.assertEqual(artifact["verdict"], verdict)
                report = json.loads((self.runner.root / run_id / "reports" / f"{version}.json").read_bytes())
                self.assertEqual(report, call["result"])
        self.assertEqual(len(task_ids), 2)
        with self.storage.records.connection() as db:
            reviews = db.execute("SELECT version, task_id, verdict FROM lab.reviews WHERE run_id = %s ORDER BY version",
                                 (run_id,)).fetchall()
        self.assertEqual([(r["version"], r["verdict"]) for r in reviews], [("v001", "fail"), ("v002", "pass")])
        self.assertEqual({r["task_id"] for r in reviews}, task_ids)

    def test_an_unavailable_reviewer_stops_the_run_until_it_is_resumed(self):
        with patch.object(review_client, "AsyncClient", new=httpx.AsyncClient), \
             patch.dict(os.environ, {"LAB_REVIEWER_URL": UNUSED_PORT}):
            run_id = self.start(reviewed=True)
        stopped = self.runner.view(run_id)
        self.assertEqual(stopped["status"], "stopped")
        self.assertRegex(stopped["events"][-1]["reason"], r"^A2A review of v001 failed: .*agent card")
        self.assertFalse(any((self.runner.root / run_id / "reports").iterdir()))
        self.runner.resume(run_id)
        self.assertEqual(self.wait(run_id)["status"], "awaiting_review")


class ProtocolErrorTests(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_tool_errors_carry_the_server_reason(self):
        with patch.object(protocol, "mcp_session", new=in_memory_session), \
             self.assertRaisesRegex(RuntimeError, "^MCP solve_level returned an error: .*Unknown draft version"):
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
