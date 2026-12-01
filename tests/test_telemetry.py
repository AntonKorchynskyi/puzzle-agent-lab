"""Usage totals, cost estimates and the designer's call trace."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage

from app import telemetry
from app.agents import designer
from app.agents.designer import SCRIPTS, design_round
from app.workflow.workspace import RunFiles

SECRET = "sk-test-secret-never-logged"


def billed(call_id, model="gpt-4.1-mini", usage=None, kind="model"):
    usage = {"input_tokens": 1000, "output_tokens": 200} if usage is None else usage
    return telemetry.record(kind, model, started=time.perf_counter(), started_at=telemetry.now(), billed=True,
                            model=model, usage=usage or None, call_id=call_id)


def local(call_id, kind="tool", name="solve_level"):
    return telemetry.record(kind, name, started=time.perf_counter(), started_at=telemetry.now(), call_id=call_id)


class LiveLikeModel(FakeMessagesListChatModel):
    """Replays responses shaped like ChatOpenAI's, with usage and a dated model name."""

    model_name: str = "gpt-4.1-mini"

    def bind_tools(self, tools, **kwargs):
        return self


def live_round(*tool_calls):
    responses = []
    for index, (name, args) in enumerate(tool_calls):
        responses.append(AIMessage(
            content="", tool_calls=[{"name": name, "args": args, "id": f"live_{index}"}],
            response_metadata={"model_name": "gpt-4.1-mini-2025-04-14"},
            usage_metadata={"input_tokens": 1200, "output_tokens": 80, "total_tokens": 1280,
                            "input_token_details": {"cache_read": 1024}}))
    return LiveLikeModel(responses=responses)


class EstimateTests(unittest.TestCase):
    def test_each_call_id_counts_once_across_nested_events(self):
        model, embedding = billed("model-1"), billed("embed-1", "text-embedding-3-small", {"input_tokens": 14}, "embedding")
        events = [
            {"action": "call", **model},
            {"action": "search_rules", "calls": [embedding]},
            {"action": "review_artifact", "calls": [model, embedding, local("solver-1")]},
            {"action": "call", **model},
        ]
        summary = telemetry.summarize(events)
        self.assertEqual(summary["calls"], {"model": 1, "embedding": 1, "tool": 1})
        self.assertEqual((summary["billed_calls"], summary["input_tokens"], summary["output_tokens"]), (2, 1014, 200))
        # 1000 input at $0.40 and 200 output at $1.60, plus 14 embedding tokens at $0.02, per million tokens.
        self.assertAlmostEqual(summary["estimated_usd"], 0.00072028)
        self.assertTrue(summary["complete"])

    def test_local_tools_delegations_and_graph_nodes_cost_nothing(self):
        events = [{"action": "call", **local("a")}, {"action": "call", **local("b", "node", "design")},
                  {"action": "call", **local("c", "delegation", "playtest")}]
        summary = telemetry.summarize(events)
        self.assertEqual((summary["billed_calls"], summary["estimated_usd"], summary["complete"]), (0, 0, True))
        self.assertNotIn("cost", events[0])

    def test_missing_usage_or_rate_makes_the_estimate_incomplete(self):
        no_usage, no_rate = billed("x", usage={}), billed("y", "unpriced-model")
        self.assertEqual(no_usage["cost"]["missing"], "usage")
        self.assertEqual((no_rate["cost"]["missing"], no_rate["cost"]["rates"]), ("rate", None))
        summary = telemetry.summarize([{"action": "call", **c} for c in (no_usage, no_rate, billed("z"))])
        self.assertFalse(summary["complete"])
        self.assertEqual(summary["incomplete_calls"], 2)
        self.assertAlmostEqual(summary["estimated_usd"], 0.00072)

    def test_estimates_use_cached_rates_and_dated_snapshots(self):
        cost = telemetry.estimate("gpt-4.1-mini-2025-04-14", {"input_tokens": 1200, "output_tokens": 80,
                                                             "cached_input_tokens": 1024})
        self.assertAlmostEqual(cost["usd"], (176 * 0.40 + 1024 * 0.10 + 80 * 1.60) / 1_000_000)
        self.assertEqual(cost["rates"]["as_of"], telemetry.RATES["as_of"])
        self.assertIsNone(telemetry.rate_for("gpt-4.1-mini-preview"))

    def test_chat_usage_maps_reported_categories(self):
        message = AIMessage(content="", usage_metadata={
            "input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
            "input_token_details": {"cache_read": 4}, "output_token_details": {"reasoning": 2}})
        self.assertEqual(telemetry.chat_usage(message), {"input_tokens": 10, "output_tokens": 5,
                                                         "cached_input_tokens": 4, "reasoning_tokens": 2})
        self.assertIsNone(telemetry.chat_usage(AIMessage(content="")))

    def test_errors_are_recorded_by_type_only(self):
        calls = []
        with self.assertRaises(RuntimeError), telemetry.timed("tool", "search_rules", calls.append, status="ok"):
            raise RuntimeError(f"Request failed with Authorization: Bearer {SECRET}")
        self.assertEqual((calls[0]["error"], calls[0]["status"]), ("RuntimeError", "error"))
        self.assertNotIn(SECRET, str(calls))

    def test_duration_spans_the_first_and_last_event(self):
        events = [{"action": "a", "at": "2026-11-30T10:00:00.000+00:00"},
                  {"action": "b", "at": "2026-11-30T10:00:02.500+00:00"}]
        self.assertEqual(telemetry.summarize(events)["duration_ms"], 2500.0)
        self.assertIsNone(telemetry.summarize(events[:1])["duration_ms"])


class DesignerTraceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.files = RunFiles.create(Path(tmp.name), "run", {"request": "Make the key necessary."})
        self.state = {"run_id": "run", "request": "Make the key necessary.", "mode": "live", "script": "repair",
                      "reviewed": False, "messages": [], "rule_ids": [], "attempt": 0, "feedback": None}
        patcher = patch.dict(os.environ, {"OPENAI_KEY": SECRET})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_billed_model_calls_carry_usage_and_cost_but_no_credentials(self):
        model = live_round(("save_plan", {"plan": "Divide the board."}),
                           ("submit_draft", {"rows": SCRIPTS["repair"][1][0], "reason": "Seal the crossing."}))
        with patch.object(designer, "designer_model", return_value=model):
            design_round(self.files, self.state)
        calls = [e for e in self.files.events() if e["action"] == "call"]
        self.assertEqual([(c["kind"], c["name"]) for c in calls], [
            ("model", "gpt-4.1-mini-2025-04-14"), ("tool", "save_plan"),
            ("model", "gpt-4.1-mini-2025-04-14"), ("tool", "submit_draft")])
        first = calls[0]
        self.assertEqual((first["billed"], first["output"], first["inputs"]), (True, ["save_plan"], 1))
        self.assertEqual(first["usage"], {"input_tokens": 1200, "output_tokens": 80, "cached_input_tokens": 1024})
        self.assertTrue(first["cost"]["complete"])
        self.assertTrue(all(c["elapsed_ms"] >= 0 and c["started_at"] for c in calls))
        summary = telemetry.summarize(self.files.events())
        self.assertEqual((summary["billed_calls"], summary["input_tokens"]), (2, 2400))
        self.assertNotIn(SECRET, (self.files.path / "events.jsonl").read_text(encoding="utf-8"))

    def test_failed_model_calls_are_recorded_without_provider_details(self):
        class FailingModel(LiveLikeModel):
            def _generate(self, *args, **kwargs):
                raise RuntimeError(f"401 for key {SECRET}")

        with patch.object(designer, "designer_model", return_value=FailingModel(responses=[])), \
             self.assertRaises(RuntimeError):
            design_round(self.files, self.state)
        log = (self.files.path / "events.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(SECRET, log)
        call = self.files.events()[-1]
        self.assertEqual((call["kind"], call["error"], call["cost"]["complete"]), ("model", "RuntimeError", False))

    def test_scripted_model_calls_are_not_billed(self):
        design_round(self.files, {**self.state, "mode": "scripted"})
        summary = telemetry.summarize(self.files.events())
        self.assertEqual((summary["calls"]["model"], summary["billed_calls"], summary["complete"]), (2, 0, True))
