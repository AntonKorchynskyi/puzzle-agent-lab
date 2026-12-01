"""Shared setup for tests that run the real graph against PostgreSQL."""

import os
import tempfile
import time
import unittest
from pathlib import Path

from app.agents.designer import DEMO_REQUEST
from app.storage.database import Storage
from app.workflow.graph import Runner
from app.workflow.publication import Decision

DATABASE_URL = os.getenv("PUZZLE_TEST_DATABASE_URL")
requires_database = unittest.skipUnless(DATABASE_URL, "Set PUZZLE_TEST_DATABASE_URL to run the workflow against PostgreSQL")


class WorkflowCase(unittest.TestCase):
    workspace_folder = ""  # The MCP server reads drafts from <root>/workspaces.

    @classmethod
    def setUpClass(cls):
        cls.storage = Storage(DATABASE_URL)
        cls.addClassCleanup(cls.storage.close)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runner = self.new_runner()

    def new_runner(self, storage=None) -> Runner:
        runner = Runner(storage or self.storage, self.root / self.workspace_folder)
        self.addCleanup(runner.shutdown)
        return runner

    def start(self, script="repair", *, reviewed=False, request=DEMO_REQUEST, runner=None) -> str:
        runner = runner or self.runner
        run_id, future = runner.create(request, "scripted", script, reviewed)
        self.addCleanup(self.forget, run_id)
        future.result(timeout=60)
        return run_id

    def forget(self, run_id):
        with self.storage.records.connection() as db:
            db.execute("DELETE FROM lab.runs WHERE run_id = %s", (run_id,))
        self.storage.checkpointer.delete_thread(run_id)

    def wait(self, run_id, runner=None):
        runner = runner or self.runner
        deadline = time.monotonic() + 60
        while run_id in runner.active:
            self.assertLess(time.monotonic(), deadline, "The run did not finish.")
            time.sleep(.02)
        return runner.view(run_id)

    def decide(self, run_id, action, note="", runner=None, **reference):
        runner = runner or self.runner
        review = runner.view(run_id)["review"] or {}
        decision = Decision(version=reference.get("version", review.get("version")),
                            sha256=reference.get("sha256", review.get("sha256")), action=action, note=note)
        stored, created = runner.decide(run_id, decision)
        return stored, created, self.wait(run_id, runner)

    def publications(self, run_id) -> int:
        with self.storage.records.connection() as db:
            return db.execute("SELECT count(*) AS n FROM lab.publications WHERE run_id = %s", (run_id,)).fetchone()["n"]
