"""The Step 4 workflow through the real graph, checkpointer and application tables."""

import hashlib
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage

from app import main
from app.agents import designer
from app.storage.database import Storage
from app.workflow import publication
from app.workflow.graph import Runner
from app.workflow.publication import ConflictingDecision, Decision, StaleDecision
from tests.workflow_support import DATABASE_URL, WorkflowCase, requires_database


@requires_database
class ReviewWorkflowTests(WorkflowCase):
    def test_restart_restores_the_pending_review_without_model_calls(self):
        run_id = self.start()
        before = self.runner.view(run_id)
        self.assertEqual(before["status"], "awaiting_review")
        self.assertEqual(before["review"]["version"], "v002")
        # A new process: fresh connection pools, checkpointer and runner on the same workspace root.
        restarted = Storage(DATABASE_URL)
        self.addCleanup(restarted.close)
        runner = self.new_runner(restarted)
        model = Mock(side_effect=AssertionError("Reopening a run must not call a model."))
        with patch.object(designer, "designer_model", model):
            self.assertEqual(runner.recover(), [])
            after = runner.view(run_id)
            self.assertEqual(after, before)
            self.assertEqual((after["attempt"], after["revisions_left"]), (2, 1))
            self.assertTrue(after["plan"])
            self.assertFalse(after["review"]["report"]["keyless_exit_reachable"])
            self.assertTrue((self.root / run_id / "reports/v001.json").is_file())
            _, created, done = self.decide(run_id, "approve", runner=runner)
        model.assert_not_called()
        self.assertTrue(created)
        self.assertEqual(done["status"], "published")
        level = publication.published_level(self.storage.records, self.root / run_id, run_id)
        self.assertEqual((level["version"], level["sha256"]), ("v002", before["review"]["sha256"]))
        self.assertEqual(level["rows"], tuple(before["review"]["rows"]))

    def test_graph_transitions_are_traced_in_order(self):
        run_id = self.start()
        view = self.runner.view(run_id)
        nodes = [(e["name"], e["status"]) for e in view["events"] if e.get("kind") == "node"]
        self.assertEqual(nodes, [("design", "ok"), ("playtest", "ok"), ("revise", "ok"), ("design", "ok"),
                                 ("playtest", "ok"), ("human_review", "paused")])
        self.assertEqual(view["usage"]["calls"]["node"], 6)
        self.assertTrue(view["usage"]["complete"])
        self.decide(run_id, "approve")
        nodes = [e["name"] for e in self.runner.view(run_id)["events"] if e.get("kind") == "node"]
        self.assertEqual(nodes[-2:], ["human_review", "publish"])

    def test_request_changes_delivers_the_note_and_needs_a_new_review(self):
        run_id = self.start()
        note = "Wall off the southwest corner."
        _, _, view = self.decide(run_id, "request_changes", note)
        self.assertEqual(view["status"], "awaiting_review")
        self.assertEqual((view["review"]["version"], view["revisions_left"]), ("v003", 0))
        self.assertTrue((self.root / run_id / "reports/v003.json").is_file())
        messages = self.runner.snapshot(run_id).values["messages"]
        feedback = [m.content for m in messages if isinstance(m, HumanMessage)][-1]
        self.assertIn(note, feedback)
        with self.assertRaises(ConflictingDecision):
            self.decide(run_id, "approve", version="v002", sha256=read_sha(self.root / run_id, "v002"))
        _, _, done = self.decide(run_id, "approve")
        self.assertEqual(done["publication"]["version"], "v003")

    def test_reject_ends_the_run_unpublished(self):
        run_id = self.start()
        _, _, done = self.decide(run_id, "reject", "Not what I asked for.")
        self.assertEqual(done["status"], "rejected")
        self.assertIsNone(done["publication"])
        with self.assertRaises(LookupError):
            publication.published_level(self.storage.records, self.root / run_id, run_id)

    def test_three_failing_drafts_end_at_the_revision_limit(self):
        run_id = self.start("limit")
        view = self.runner.view(run_id)
        self.assertEqual((view["status"], view["attempt"], view["review"]), ("revision_limit", 3, None))
        self.assertEqual(view["reason"], "The last allowed draft failed its playtest.")
        self.assertEqual(sorted(p.name for p in (self.root / run_id / "reports").iterdir()),
                         ["v001.json", "v002.json", "v003.json"])
        self.assertEqual(self.publications(run_id), 0)

    def test_a_change_request_on_the_third_draft_ends_the_run(self):
        run_id = self.start()
        self.decide(run_id, "request_changes", "Wall off the southwest corner.")
        _, _, done = self.decide(run_id, "request_changes", "One more change.")
        self.assertEqual(done["status"], "revision_limit")
        self.assertEqual(done["reason"], "Changes were requested after the last allowed draft.")
        self.assertFalse((self.root / run_id / "drafts/v004.json").exists())
        self.assertEqual(self.publications(run_id), 0)

    def test_stale_conflicting_and_duplicate_decisions(self):
        run_id = self.start()
        review = self.runner.view(run_id)["review"]
        for reference in ({"version": "v001", "sha256": read_sha(self.root / run_id, "v001")},
                          {"version": "v002", "sha256": "0" * 64}):
            with self.subTest(reference=reference), self.assertRaises(StaleDecision):
                self.runner.decide(run_id, Decision(**reference, action="approve"))
        first, created, done = self.decide(run_id, "approve")
        again, repeated, _ = self.decide(run_id, "approve", version=review["version"], sha256=review["sha256"])
        self.assertEqual((created, repeated, first), (True, False, again))
        with self.assertRaises(ConflictingDecision):
            self.decide(run_id, "reject", version=review["version"], sha256=review["sha256"])
        self.assertEqual(done["status"], "published")
        self.assertEqual(self.publications(run_id), 1)
        self.assertEqual([e["action"] for e in done["events"]].count("decision"), 1)

    def test_restart_between_recording_a_decision_and_publishing(self):
        run_id = self.start()
        review = self.runner.view(run_id)["review"]
        decision = Decision(version=review["version"], sha256=review["sha256"], action="approve")
        # The decision committed, then the process died before the graph resumed.
        publication.record_decision(self.storage.records, run_id, review, decision)
        # The publication committed too, then the process died before the checkpoint was written.
        publication.publish(self.storage.records, run_id, review["version"], review["sha256"])
        runner = self.new_runner()
        self.assertEqual(len(runner.recover()), 1)
        done = self.wait(run_id, runner)
        self.assertEqual(done["status"], "published")
        self.assertEqual(runner.recover(), [])
        self.assertEqual(self.publications(run_id), 1)
        self.assertEqual(publication.publish(self.storage.records, run_id, review["version"], review["sha256"])["version"], "v002")

    def test_publication_requires_an_approval_for_that_digest(self):
        run_id = self.start()
        review = self.runner.view(run_id)["review"]
        with self.assertRaises(StaleDecision):
            publication.publish(self.storage.records, run_id, review["version"], review["sha256"])
        self.decide(run_id, "approve")
        with self.assertRaises(StaleDecision):
            publication.publish(self.storage.records, run_id, "v001", read_sha(self.root / run_id, "v001"))
        self.assertEqual(self.publications(run_id), 1)

    def test_the_latest_approval_is_the_level_to_play(self):
        latest = lambda root=self.root: publication.latest_level(self.storage.records, root)
        self.assertIsNone(latest())
        rejected = self.start()
        self.decide(rejected, "reject")
        self.assertIsNone(latest())
        first = self.start()
        self.decide(first, "approve")
        self.assertEqual((latest()["run_id"], latest()["version"]), (first, "v002"))
        second = self.start("first-pass")
        self.decide(second, "approve")
        level = latest()
        self.assertEqual((level["run_id"], level["version"]), (second, "v001"))
        self.assertEqual(level["rows"], read_rows(self.root / second, "v001"))
        # Another workspace root shares the database. Its approvals are not this lab's level.
        other_dir = tempfile.TemporaryDirectory()
        self.addCleanup(other_dir.cleanup)
        other_root = Path(other_dir.name)
        other = Runner(self.storage, other_root)
        self.addCleanup(other.shutdown)
        elsewhere = self.start(runner=other)
        self.decide(elsewhere, "approve", runner=other)
        self.assertEqual(latest()["run_id"], second)
        self.assertEqual(latest(other_root)["run_id"], elsewhere)

    def test_a_stopped_run_resumes_from_its_checkpoint(self):
        from app.workflow import graph

        solve, calls = graph.solve_frozen, []

        def flaky_solver(*args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                raise ValueError("Solver offline.")
            return solve(*args, **kwargs)

        model = Mock(side_effect=designer.designer_model)
        with patch.object(graph, "solve_frozen", flaky_solver), \
             patch.object(designer, "designer_model", model):
            run_id = self.start()
            stopped = self.runner.view(run_id)
            self.assertEqual(stopped["status"], "stopped")
            self.assertEqual({**stopped["events"][-1], "at": None}, {"action": "stopped", "at": None, "reason": "Solver offline."})
            self.runner.resume(run_id)
            resumed = self.wait(run_id)
        self.assertEqual(resumed["status"], "awaiting_review")
        self.assertEqual(resumed["review"]["version"], "v002")
        self.assertEqual(model.call_count, 2)  # v001 was not redesigned.
        with self.assertRaises(ConflictingDecision):
            self.runner.resume(run_id)


@requires_database
class ReviewApiTests(WorkflowCase):
    def setUp(self):
        super().setUp()
        patcher = patch.object(main, "_runner", self.runner)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(main.app)

    def wait_for(self, run_id, status):
        deadline = time.monotonic() + 60
        while (data := self.client.get(f"/api/runs/{run_id}").json())["status"] != status:
            self.assertLess(time.monotonic(), deadline, data["status"])
            time.sleep(.05)
        return data

    def test_review_and_play_through_the_api(self):
        response = self.client.post("/api/runs", json={"mode": "scripted", "request": "Make a key maze."})
        self.assertEqual(response.status_code, 202)
        run_id = response.json()["run_id"]
        self.addCleanup(self.forget, run_id)
        review = self.wait_for(run_id, "awaiting_review")["review"]
        self.assertEqual(self.client.get(f"/api/runs/{run_id}/level").status_code, 404)
        url = f"/api/runs/{run_id}/decision"
        missing_note = self.client.post(url, json={**reference(review), "action": "request_changes", "note": " "})
        self.assertEqual(missing_note.status_code, 422)
        self.assertIn("Describe the change", missing_note.json()["detail"])
        stale = self.client.post(url, json={**reference(review), "sha256": "0" * 64, "action": "approve"})
        self.assertEqual(stale.status_code, 409)
        approved = self.client.post(url, json={**reference(review), "action": "approve"})
        self.assertEqual(approved.json()["duplicate"], False)
        self.wait_for(run_id, "published")
        repeated = self.client.post(url, json={**reference(review), "action": "approve"})
        self.assertEqual((repeated.status_code, repeated.json()["duplicate"]), (200, True))
        self.assertEqual(self.client.post(url, json={**reference(review), "action": "reject"}).status_code, 409)

        level = self.client.get(f"/api/runs/{run_id}/level").json()
        self.assertEqual((level["version"], level["sha256"], level["rows"]), (review["version"], review["sha256"], review["rows"]))
        self.assertFalse(self.client.get(f"/api/runs/{run_id}/solve").json()["keyless_exit_reachable"])
        state = level["start"]
        for direction in ("right", "down", "down", "right"):
            state = self.client.post(f"/api/runs/{run_id}/move", json={**state, "direction": direction}).json()["state"]
        self.assertEqual((state["row"], state["col"]), (4, 1))  # The repaired wall blocks the bottom-row crossing.

        (self.root / run_id / "drafts" / f"{review['version']}.json").write_text('{"rows": []}')
        self.assertEqual(self.client.get(f"/api/runs/{run_id}/level").status_code, 409)

    def test_the_play_page_level_is_the_latest_approval(self):
        self.assertEqual(self.client.get("/api/levels/latest").json(), {"level": None})
        run_id = self.start()
        review = self.runner.view(run_id)["review"]
        self.assertEqual(self.client.get("/api/levels/latest").json(), {"level": None})
        self.decide(run_id, "approve")
        level = self.client.get("/api/levels/latest").json()["level"]
        self.assertEqual((level["run_id"], level["version"], level["sha256"], level["rows"]),
                         (run_id, review["version"], review["sha256"], list(review["rows"])))
        self.assertEqual(level["start"], {"row": 2, "col": 0, "has_key": False})
        (self.root / run_id / "drafts" / f"{review['version']}.json").write_text('{"rows": []}')
        response = self.client.get("/api/levels/latest")
        self.assertEqual(response.status_code, 409)
        self.assertIn("no longer matches", response.json()["detail"])

    def test_unknown_runs_and_resume_conflicts(self):
        missing = uuid4().hex
        self.assertEqual(self.client.get(f"/api/runs/{missing}").status_code, 404)
        self.assertEqual(self.client.post(f"/api/runs/{missing}/resume").status_code, 404)
        self.assertEqual(self.client.post(f"/api/runs/{missing}/decision", json={
            "version": "v001", "sha256": "0" * 64, "action": "approve"}).status_code, 404)
        run_id = self.start()
        self.assertEqual(self.client.post(f"/api/runs/{run_id}/resume").status_code, 409)


def reference(review):
    return {"version": review["version"], "sha256": review["sha256"]}


def read_sha(run_path, version):
    return hashlib.sha256((run_path / "drafts" / f"{version}.json").read_bytes()).hexdigest()


def read_rows(run_path, version):
    return tuple(json.loads((run_path / "drafts" / f"{version}.json").read_bytes())["rows"])
