import json
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from a2a.types import Task
from a2a.utils import new_data_artifact
from langchain_core.messages import AIMessage

from app.game.rules import Grid
from app.game.solver import solve


class ReviewProtocolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.agents import review_client, reviewer

        self.client = review_client
        self.reviewer = reviewer
        self.ref = {"run_id": "a" * 32, "version": "v001", "sha256": "1" * 64}
        self.assignment = {
            **self.ref, "rule_ids": ["door-01"], "request": "Collect the key before reaching the exit.",
        }

    async def delegate(self, solve_tool):
        # Exercise Agent Card discovery, JSON-RPC serialization, task storage,
        # and artifact decoding while substituting only the external MCP tool.
        transport = httpx.ASGITransport(app=self.reviewer.app)
        with patch.object(self.reviewer, "call_tool", solve_tool), patch.object(
            self.client, "AsyncClient", return_value=httpx.AsyncClient(transport=transport)
        ):
            return await self.client.delegate_review(self.assignment)

    def evidence(self, fixture):
        path = Path(__file__).resolve().parents[1] / "fixtures" / f"{fixture}.json"
        rows = json.loads(path.read_bytes())["rows"]
        return {**self.ref, **asdict(solve(Grid(tuple(rows))))}

    async def test_reviewer_returns_solver_witness_and_verdict(self):
        for fixture, verdict, witness in (
            ("bypass", "fail", "keyless_route"),
            ("valid", "pass", "key_route"),
            ("unreachable", "fail", None),
        ):
            with self.subTest(fixture=fixture):
                evidence = self.evidence(fixture)
                tool = AsyncMock(return_value=evidence)
                result = await self.delegate(tool)
                self.assertTrue(result["task_id"])
                self.assertEqual(result["verdict"], verdict)
                self.assertEqual(result["rule_ids"], ["door-01"])
                self.assertEqual(result["sha256"], self.ref["sha256"])
                self.assertEqual(result["mcp_call"], {"tool": "solve_level", "arguments": self.ref})
                tool.assert_awaited_once_with("solve_level", self.ref)
                if witness:
                    self.assertEqual(result["evidence"][witness], list(evidence[witness]))
                    self.assertIn(" ".join(evidence[witness]), result["explanation"])
                else:
                    self.assertIn("unreachable", result["explanation"].lower())

    async def test_solver_error_fails_the_task_with_an_identifiable_reason(self):
        with self.assertRaisesRegex(RuntimeError, r"task \S+ failed.*digest"):
            await self.delegate(AsyncMock(side_effect=ValueError("Draft digest mismatch.")))

    async def test_rejects_solver_result_for_a_different_draft(self):
        evidence = {**self.evidence("valid"), "sha256": "2" * 64}
        with self.assertRaisesRegex(RuntimeError, r"task \S+ failed.*reference"):
            await self.delegate(AsyncMock(return_value=evidence))

    async def test_missing_evidence_never_yields_a_passing_verdict(self):
        evidence = {**self.evidence("valid"), "key_route": None}
        with self.assertRaisesRegex(RuntimeError, r"task \S+ failed"):
            await self.delegate(AsyncMock(return_value=evidence))

    async def test_live_reviewer_comment_cannot_override_solver_verdict(self):
        self.assignment["reviewer_mode"] = "live"
        model = AsyncMock()
        model.ainvoke.return_value = AIMessage(
            content='{"verdict":"pass"}', response_metadata={"model_name": "gpt-4.1-mini-2025-04-14"},
            usage_metadata={"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100,
                            "input_token_details": {"cache_read": 200}})
        with patch("app.settings.live_model", return_value=model):
            result = await self.delegate(AsyncMock(return_value=self.evidence("bypass")))
        solver_call, model_call = result["calls"]
        self.assertEqual((solver_call["kind"], solver_call["name"], solver_call["billed"]), ("tool", "solve_level", False))
        self.assertEqual((model_call["kind"], model_call["model"], model_call["billed"]), ("model", "gpt-4.1-mini-2025-04-14", True))
        self.assertEqual(model_call["usage"], {"input_tokens": 1000, "output_tokens": 100, "cached_input_tokens": 200})
        # 800 uncached at $0.40, 200 cached at $0.10 and 100 output at $1.60 per million tokens.
        self.assertAlmostEqual(model_call["cost"]["usd"], 0.0005)
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(result["model_comment"], '{"verdict":"pass"}')
        self.assertTrue(result["evidence"]["keyless_route"])
        messages = model.ainvoke.await_args.args[0]
        self.assertEqual(messages[0][0], "system")
        self.assertIn("keyless", messages[0][1])
        model_input = json.loads(messages[1][1])
        self.assertEqual(model_input["assignment"], self.assignment)
        self.assertEqual(model_input["solver_evidence"], result["evidence"])

    async def test_live_model_errors_do_not_expose_provider_details(self):
        self.assignment["reviewer_mode"] = "live"
        model = AsyncMock()
        model.ainvoke.side_effect = RuntimeError("sensitive provider request body")
        with patch("app.settings.live_model", return_value=model), self.assertRaises(RuntimeError) as raised:
            await self.delegate(AsyncMock(return_value=self.evidence("valid")))
        self.assertIn("reviewer model", str(raised.exception))
        self.assertNotIn("sensitive", str(raised.exception))

    async def test_designer_rejects_stale_or_contradictory_completed_artifacts(self):
        review = await self.delegate(AsyncMock(return_value=self.evidence("valid")))
        stale_ref = {**self.ref, "version": "v002"}
        for changes in (
            stale_ref,
            {"task_id": "previous-task"},
            {"rule_ids": ["other-rule"]},
            {"mcp_call": {"tool": "solve_level", "arguments": stale_ref}},
            {"evidence": {**review["evidence"], **stale_ref}},
            {"verdict": "fail"},
        ):
            with self.subTest(changes=changes):
                artifact = new_data_artifact("playtest", {**review, **changes})
                task = Task(id=review["task_id"], context_id="test", status={"state": "completed"},
                            artifacts=[artifact])
                parsed = self.client.Assignment.model_validate(self.assignment)
                with self.assertRaises(ValueError):
                    self.client.completed_review(task, parsed)
