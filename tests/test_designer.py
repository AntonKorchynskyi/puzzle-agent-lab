"""Offline checks for one design round, the run files, and decision validation."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import ValidationError

from app.agents import designer
from app.agents.designer import SCRIPTS, design_round, scratch_backend, scripted_round
from app.main import app
from app.workflow.publication import Decision
from app.workflow.workspace import RunFiles, read_draft

REQUEST = "Make the key necessary."


def state(attempt=0, script="repair", **changes):
    return {"run_id": "run", "request": REQUEST, "mode": "scripted", "script": script, "reviewed": False,
            "messages": [], "rule_ids": [], "attempt": attempt, "feedback": None, **changes}


class DesignRoundTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.files = RunFiles.create(self.root, "run", {"request": REQUEST})

    def test_rounds_number_drafts_and_carry_the_conversation(self):
        first = design_round(self.files, state())
        self.assertEqual(first["draft"]["version"], "v001")
        self.assertTrue(self.files.read_plan().strip())
        feedback = "The playtest of v001 failed. Submit a repaired grid as v002."
        second = design_round(self.files, state(1, messages=first["messages"], feedback=feedback))
        self.assertEqual(second["draft"]["version"], "v002")
        human = [m.content for m in second["messages"] if isinstance(m, HumanMessage)]
        self.assertEqual(human, [REQUEST, feedback])
        self.assertEqual(second["messages"][:len(first["messages"])], first["messages"])
        for result, (rows, _) in zip((first, second), SCRIPTS["repair"]):
            draft = result["draft"]
            raw = (self.files.path / "drafts" / f"{draft['version']}.json").read_bytes()
            self.assertEqual(draft["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(list(read_draft(self.files.path, **draft)), rows)
        self.assertEqual([e["action"] for e in self.files.events() if e["action"] != "call"],
                         ["save_plan", "submit_draft", "submit_draft"])

    def test_round_ends_when_the_draft_is_frozen(self):
        model = scripted_round("repair", 0, reviewed=False)
        model.responses.insert(2, AIMessage(content="", tool_calls=[{
            "name": "submit_draft", "id": "extra", "args": {"rows": ["....."] * 5, "reason": "Extra"}}]))
        with patch.object(designer, "designer_model", return_value=model):
            result = design_round(self.files, state())
        self.assertEqual(result["draft"]["version"], "v001")
        self.assertFalse((self.files.path / "drafts" / "v002.json").exists())

    def test_model_can_correct_a_malformed_submission(self):
        model = scripted_round("repair", 0, reviewed=False)
        model.responses.insert(1, AIMessage(content="", tool_calls=[{
            "name": "submit_draft", "id": "invalid-grid", "args": {"rows": ["...."], "reason": "First attempt"}}]))
        with patch.object(designer, "designer_model", return_value=model):
            result = design_round(self.files, state())
        self.assertEqual(result["draft"]["version"], "v001")
        self.assertIn("tool_error", [event["action"] for event in self.files.events()])

    def test_round_without_a_draft_stops_with_a_reason(self):
        model = designer.ScriptedDesigner(responses=[AIMessage(content="I am done.")])
        with patch.object(designer, "designer_model", return_value=model), \
             self.assertRaisesRegex(designer.ServiceFailure, "without submitting v001"):
            design_round(self.files, state())

    def test_scripted_round_repeats_after_a_restart(self):
        first = scripted_round("limit", 2, reviewed=False).responses
        again = scripted_round("limit", 2, reviewed=False).responses
        self.assertEqual(first, again)
        self.assertEqual(first[0].tool_calls[0]["name"], "submit_draft")


class RunFilesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.files = RunFiles.create(self.root, "run", {"request": REQUEST})

    def test_numbered_files_are_written_once(self):
        rows = SCRIPTS["repair"][0][0]
        digest = self.files.freeze("v001", rows)
        self.assertEqual(self.files.freeze("v001", rows), digest)
        with self.assertRaisesRegex(ValueError, "already frozen"):
            self.files.freeze("v001", SCRIPTS["repair"][1][0])
        with self.assertRaisesRegex(ValueError, "Unknown draft version"):
            self.files.freeze("v004", rows)
        evidence = {"version": "v001", "sha256": digest, "exit_reachable": True}
        self.assertEqual(self.files.write_report(evidence), "reports/v001.json")
        self.assertEqual(self.files.write_report(evidence), "reports/v001.json")
        with self.assertRaisesRegex(ValueError, "different evidence"):
            self.files.write_report({**evidence, "exit_reachable": False})
        self.assertEqual(json.loads((self.files.path / "drafts/v001.json").read_bytes())["rows"], rows)

    def test_plan_is_saved_once_and_digest_changes_are_detected(self):
        self.assertIn("Plan saved", self.files.plan("Divide the board."))
        with self.assertRaisesRegex(ValueError, "already saved"):
            self.files.plan("Another plan.")
        digest = self.files.freeze("v001", SCRIPTS["repair"][0][0])
        with self.assertRaisesRegex(ValueError, "digest"):
            read_draft(self.files.path, "v001", "0" * 64)
        (self.files.path / "drafts/v001.json").write_text('{"rows": []}')
        with self.assertRaisesRegex(ValueError, "digest"):
            read_draft(self.files.path, "v001", digest)

    def test_workspaces_are_distinct(self):
        other = RunFiles.create(self.root, "other", {"request": "Second request"})
        self.assertEqual(other.events(), [])
        scratch = scratch_backend(self.files)
        self.assertIsNone(scratch.write("/note.md", "my note").error)
        self.assertEqual((self.files.path / "scratch/note.md").read_text(), "my note")
        self.assertIsNotNone(scratch_backend(other).read("/note.md").error)
        self.files.freeze("v001", SCRIPTS["repair"][0][0])
        self.assertIsNotNone(scratch.read("/drafts/v001.json").error)

    def test_event_details_cannot_replace_the_action(self):
        with self.assertRaises(ValueError):
            self.files.record("decision", action="approve")


class DecisionTests(unittest.TestCase):
    def test_decisions_name_a_draft_and_change_requests_need_a_note(self):
        reference = {"version": "v002", "sha256": "a" * 64}
        self.assertEqual(Decision(**reference, action="request_changes", note="  Add a wall.  ").note, "Add a wall.")
        for bad in ({"action": "request_changes", "note": " "}, {"action": "publish"},
                    {"action": "approve", "version": "v004"}, {"action": "approve", "sha256": "z" * 64}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                Decision.model_validate({**reference, **bad})


class ApiWithoutServicesTests(unittest.TestCase):
    def test_missing_key_only_blocks_live_requests(self):
        with tempfile.TemporaryDirectory() as tmp, patch("app.settings.ROOT", Path(tmp)), \
             patch.dict(os.environ, {"OPENAI_KEY": ""}):
            client = TestClient(app)
            response = client.post("/api/runs", json={"mode": "live", "request": "Design a maze"})
            self.assertEqual(response.status_code, 422)
            self.assertIn("OPENAI_KEY", response.json()["detail"])
            self.assertEqual(client.get("/").status_code, 200)

    def test_fixture_endpoints_are_gone(self):
        client = TestClient(app)
        self.assertEqual(client.get("/api/fixtures").status_code, 404)
        self.assertEqual(client.get("/api/fixtures/valid/solve").status_code, 404)

    def test_missing_database_is_reported_and_the_play_page_still_loads(self):
        from app import main

        with patch.object(main, "_runner", None), \
             patch.dict(os.environ, {"LAB_DATABASE_URL": "postgresql://lab@127.0.0.1:9/missing?connect_timeout=1"}), \
             patch("app.storage.database._storage", None):
            client = TestClient(app)
            response = client.post("/api/runs", json={"mode": "scripted", "request": "Design a maze"})
            self.assertEqual(response.status_code, 503)
            self.assertIn("LAB_DATABASE_URL", response.json()["detail"])
            self.assertNotIn("127.0.0.1:9", response.json()["detail"])
            latest = client.get("/api/levels/latest")
            self.assertEqual(latest.status_code, 503)
            self.assertIn("LAB_DATABASE_URL", latest.json()["detail"])
            self.assertNotIn("127.0.0.1:9", latest.json()["detail"])
            self.assertEqual(client.get("/").status_code, 200)
