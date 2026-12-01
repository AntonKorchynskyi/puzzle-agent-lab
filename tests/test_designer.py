import hashlib
import json
import tempfile
import unittest
from langchain_core.messages import AIMessage
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.agents.designer import run_designer, scratch_backend, scripted_model
from app.workflow.workspace import Workspace
from app.main import app


class DesignerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run = Workspace(self.root, "Make the key necessary.", "scripted")

    def test_script_revises_after_solver_evidence(self):
        run_designer(self.run, scripted_model())
        data = self.run.snapshot()
        self.assertEqual(data["status"], "tested_candidate")
        self.assertTrue((self.run.path / "plan.md").read_text().strip())
        for version, bypass in (("v001", True), ("v002", False)):
            draft = (self.run.path / "drafts" / f"{version}.json").read_bytes()
            report = json.loads((self.run.path / "reports" / f"{version}.json").read_bytes())
            self.assertEqual(report["sha256"], hashlib.sha256(draft).hexdigest())
            self.assertEqual(report["keyless_exit_reachable"], bypass)
            self.assertEqual(json.loads(draft)["rows"][4][2], "." if bypass else "#")

    def test_third_failed_playtest_ends_run(self):
        run_designer(self.run, scripted_model(("bypass",) * 3))
        self.assertEqual(self.run.snapshot()["status"], "revision_limit")
        self.assertEqual(len(list((self.run.path / "drafts").glob("*.json"))), 3)
        self.assertRaises(ValueError, self.run.submit, ["....."] * 5, "another draft")

    def test_workspaces_are_distinct(self):
        other = Workspace(self.root, "Second request", "scripted")
        self.assertNotEqual(self.run.path, other.path)
        self.assertEqual(other.snapshot()["events"], [])
        scratch = scratch_backend(self.run)
        self.assertIsNone(scratch.write("/note.md", "my note").error)
        self.assertEqual((self.run.path / "scratch/note.md").read_text(), "my note")
        self.assertIsNotNone(scratch_backend(other).read("/note.md").error)
        self.run.plan("Divide the maze.")
        self.run.submit([".K#..", "..#.#", "P.D.E", "..#..", "....."], "Initial layout")
        self.assertIsNotNone(scratch.read("/drafts/v001.json").error)

    def test_model_can_correct_a_malformed_submission(self):
        model = scripted_model()
        model.responses.insert(1, AIMessage(content="", tool_calls=[{
            "name": "submit_draft", "id": "invalid-grid",
            "args": {"rows": ["...."], "reason": "First attempt"},
        }]))
        run_designer(self.run, model)
        snapshot = self.run.snapshot()
        self.assertEqual(snapshot["status"], "tested_candidate")
        self.assertIn("tool_error", [event["action"] for event in snapshot["events"]])

    def test_missing_key_only_blocks_live_requests(self):
        with patch("app.settings.ROOT", self.root), patch.dict("os.environ", {"OPENAI_KEY": ""}):
            with TestClient(app) as client:
                response = client.post("/api/runs", json={"mode": "live", "request": "Design a maze"})
                self.assertEqual(response.status_code, 422)
                self.assertIn("OPENAI_KEY", response.json()["detail"])
                self.assertTrue(client.get("/api/fixtures/valid/solve").json()["exit_reachable"])
