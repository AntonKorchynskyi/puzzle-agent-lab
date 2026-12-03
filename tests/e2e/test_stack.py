"""Check the running lab stack over HTTP, the way the browser uses it.

Set LAB_E2E_URL, for example http://127.0.0.1:8000. Optional switches:
- LAB_E2E_REVIEWED=1 runs the demos through rule search and the A2A reviewer (one billed embedding each).
- LAB_E2E_LIVE=1 adds a live OpenAI designer run (billed).
- LAB_E2E_NO_KEY=1 checks that a stack started without OPENAI_KEY refuses live runs.
"""

import os
import time
import unittest
from datetime import datetime

import httpx

BASE = os.getenv("LAB_E2E_URL")
REVIEWED = bool(os.getenv("LAB_E2E_REVIEWED"))
REQUEST = "Make a maze where I must collect the key before reaching the exit."


@unittest.skipUnless(BASE, "Set LAB_E2E_URL to check a running stack")
class StackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = httpx.Client(base_url=BASE, timeout=30)
        cls.addClassCleanup(cls.api.close)

    def run_until(self, run_id, *statuses, timeout=120):
        deadline = time.monotonic() + timeout
        while (run := self.api.get(f"/api/runs/{run_id}").json())["status"] == "running":
            self.assertLess(time.monotonic(), deadline, "The run did not pause or finish in time.")
            time.sleep(.5)
        self.assertIn(run["status"], statuses, run["events"][-1])
        return run

    def start(self, **body):
        response = self.api.post("/api/runs", json={"request": REQUEST, "mode": "scripted", "reviewed": REVIEWED, **body})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["run_id"]

    def approve_and_play(self, run):
        review = run["review"]
        response = self.api.post(f"/api/runs/{run['run_id']}/decision", json={
            "version": review["version"], "sha256": review["sha256"], "action": "approve"})
        self.assertEqual(response.status_code, 200, response.text)
        done = self.run_until(run["run_id"], "published")
        level = self.api.get(f"/api/runs/{run['run_id']}/level").json()
        self.assertEqual((level["version"], level["sha256"]), (review["version"], review["sha256"]))
        self.assertEqual(done["publication"]["sha256"], review["sha256"])
        latest = self.api.get("/api/levels/latest").json()["level"]
        self.assertEqual((latest["run_id"], latest["sha256"]), (run["run_id"], review["sha256"]))
        return done

    def assert_trace(self, run):
        """Ordered events, timed calls, and a usage summary that names its rates."""
        events = run["events"]
        times = [datetime.fromisoformat(e["at"]) for e in events]
        self.assertEqual(times, sorted(times))
        calls = [e for e in events if e["action"] == "call"]
        self.assertTrue(calls and all(c["elapsed_ms"] >= 0 for c in calls))
        self.assertIn("node", run["usage"]["calls"])
        self.assertGreater(run["usage"]["duration_ms"], 0)
        self.assertTrue(run["usage"]["complete"], run["usage"])
        actions = [e["action"] for e in events]
        self.assertIn("decision", actions)
        self.assertEqual(actions[-2:], ["published", "call"])

    def solver_results(self, run):
        """Each version's solver evidence, from the local solver or the reviewer's MCP call."""
        return {e["result"]["version"]: e["result"] for e in run["events"] if e["action"] in ("solve_level", "review_tool")}

    def test_the_play_page_serves_the_latest_approval(self):
        run = self.approve_and_play(self.run_until(self.start(script="first-pass"), "awaiting_review"))
        level = self.api.get("/api/levels/latest").json()["level"]
        report = self.api.get(f"/api/runs/{run['run_id']}/solve").json()
        state = level["start"]
        for direction in report["key_route"]:
            result = self.api.post(f"/api/runs/{run['run_id']}/move", json={**state, "direction": direction}).json()
            state = result["state"]
        self.assertEqual((result["won"], state["has_key"]), (True, True))
        self.assertIsNone(report["keyless_route"])
        self.assertEqual(self.api.get("/api/fixtures").status_code, 404)

    def test_first_pass_demo_publishes_its_first_draft(self):
        run = self.run_until(self.start(script="first-pass"), "awaiting_review")
        self.assertEqual((run["review"]["version"], run["attempt"]), ("v001", 1))
        done = self.approve_and_play(run)
        self.assert_trace(done)
        self.assertEqual(list(self.solver_results(done)), ["v001"])

    def test_repair_demo_keeps_the_failing_report_beside_the_passing_one(self):
        run = self.run_until(self.start(script="repair"), "awaiting_review")
        done = self.approve_and_play(run)
        self.assert_trace(done)
        results = self.solver_results(done)
        self.assertEqual(list(results), ["v001", "v002"])
        self.assertTrue(results["v001"]["keyless_exit_reachable"])
        self.assertEqual(results["v001"]["keyless_route"], ["right", "down", "down", "right", "right", "up", "up", "right"])
        self.assertFalse(results["v002"]["keyless_exit_reachable"])
        self.assertEqual(done["publication"]["version"], "v002")

    @unittest.skipUnless(os.getenv("LAB_E2E_LIVE"), "Set LAB_E2E_LIVE=1 for a billed live run")
    def test_live_run_reports_usage_and_cost(self):
        run = self.run_until(self.start(mode="live"), "awaiting_review", "revision_limit", timeout=300)
        usage = run["usage"]
        self.assertGreater(usage["billed_calls"], 0)
        self.assertGreater(usage["input_tokens"], 0)
        self.assertTrue(usage["complete"], usage)
        self.assertGreater(usage["estimated_usd"], 0)
        if run["status"] == "awaiting_review":
            self.approve_and_play(run)

    @unittest.skipUnless(os.getenv("LAB_E2E_NO_KEY"), "Set LAB_E2E_NO_KEY=1 when the stack has no OPENAI_KEY")
    def test_live_runs_report_the_missing_key(self):
        response = self.api.post("/api/runs", json={"request": REQUEST, "mode": "live"})
        self.assertEqual(response.status_code, 422)
        self.assertIn("OPENAI_KEY", response.json()["detail"])
