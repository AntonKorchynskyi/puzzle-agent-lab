"""Opt in with PUZZLE_TEST_SERVICE_URL. The real search makes one billed embedding request."""

import asyncio
import os
import unittest

import httpx

from app.agents.review_client import delegate_review


@unittest.skipUnless(os.getenv("PUZZLE_TEST_SERVICE_URL"), "Requires the running lab services")
class LocalServiceTests(unittest.IsolatedAsyncioTestCase):
    async def wait(self, api, run_id, *statuses):
        async with asyncio.timeout(120):
            while True:
                response = await api.get(f"/api/runs/{run_id}")
                response.raise_for_status()
                run = response.json()
                if run["status"] != "running":
                    self.assertIn(run["status"], statuses, run["events"][-1])
                    return run
                await asyncio.sleep(.25)

    async def test_reviewed_repair_approval_and_bad_digest(self):
        request = "Make a maze where I must collect the key before reaching the exit."
        async with httpx.AsyncClient(base_url=os.environ["PUZZLE_TEST_SERVICE_URL"]) as api:
            response = await api.post("/api/runs", json={"mode": "scripted", "request": request, "reviewed": True})
            response.raise_for_status()
            run_id = response.json()["run_id"]
            run = await self.wait(api, run_id, "awaiting_review")
            events = run["events"]
            passages = next(e["passages"] for e in events if e["action"] == "search_rules")
            self.assertIn(("door-01", "rulebook/game.md"), [(p["id"], p["source"]) for p in passages])
            for version, verdict in (("v001", "fail"), ("v002", "pass")):
                draft, assignment, call, artifact, decision = [
                    e for e in events if e.get("version") == version and e["action"] != "call"]
                self.assertEqual(assignment["rule_ids"], [p["id"] for p in passages])
                self.assertEqual(call["arguments"]["sha256"], draft["sha256"])
                self.assertEqual(call["result"]["sha256"], artifact["sha256"])
                self.assertEqual(call["task_id"], artifact["task_id"])
                self.assertEqual(decision["task_id"], artifact["task_id"])
                self.assertEqual(artifact["verdict"], verdict)

            review = run["review"]
            response = await api.post(f"/api/runs/{run_id}/decision", json={
                "version": review["version"], "sha256": review["sha256"], "action": "approve"})
            response.raise_for_status()
            await self.wait(api, run_id, "published")
            level = (await api.get(f"/api/runs/{run_id}/level")).json()
            self.assertEqual((level["version"], level["sha256"]), (review["version"], review["sha256"]))

        with self.assertRaisesRegex(RuntimeError, r"task \S+ failed: .*Draft digest mismatch"):
            await delegate_review({"run_id": run_id, "version": "v002", "sha256": "0" * 64,
                                   "rule_ids": ["door-01"], "request": request})
