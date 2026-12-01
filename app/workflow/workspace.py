"""One writer per run. The UI reads completed lines from its event log."""

import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path
from threading import RLock
from uuid import uuid4

from app.game.rules import Grid
from app.game.solver import solve


def write_json(path, data):
    with path.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, indent=2, ensure_ascii=False)
        file.write("\n")


def read_run(path):
    data = json.loads((path / "request.json").read_bytes())
    with (path / "events.jsonl").open("rb") as log:
        events = [json.loads(line) for line in log if line.endswith(b"\n")]
    data.update(events=events, status=events[-1]["status"] if events else "running")
    return data


def solve_frozen(run_path: Path, version: str, sha256: str) -> dict:
    """Check the identity of the bytes that the shared Python solver will play."""
    if not re.fullmatch(r"v00[1-3]", version):
        raise ValueError("Unknown draft version.")
    raw = (run_path / "drafts" / f"{version}.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError("Draft digest mismatch.")
    report = solve(Grid(tuple(json.loads(raw)["rows"])))
    return {"run_id": run_path.name, "version": version, "sha256": sha256, **asdict(report)}


class Workspace:
    def __init__(self, root: Path, request: str, mode: str, reviewed: bool = False):
        self.path = root / uuid4().hex
        self.path.mkdir(parents=True)
        for folder in ("drafts", "reports", "scratch"):
            (self.path / folder).mkdir()
        self.status = "running"
        self.attempt = 0
        self.pending = None
        self.lock = RLock()
        (self.path / "events.jsonl").touch()
        write_json(self.path / "request.json", {
            "run_id": self.path.name, "request": request, "mode": mode, "reviewed": reviewed,
        })

    def snapshot(self):
        return read_run(self.path)

    def record(self, action, **details):
        event = {"action": action, "status": self.status, **details}
        with (self.path / "events.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(event) + "\n")

    def plan(self, plan):
        with self.lock:
            if not plan.strip() or (self.path / "plan.md").exists():
                raise ValueError("Save one nonempty plan before drafting.")
            with (self.path / "plan.md").open("x", encoding="utf-8") as file:
                file.write(plan)
            self.record("save_plan", plan=plan)
            return "Plan saved. Submit the first draft."

    def submit(self, rows, reason):
        with self.lock:
            if self.status != "running" or self.attempt >= 3 or self.pending:
                raise ValueError("A new draft is not available. Test the pending draft first.")
            if not (self.path / "plan.md").exists():
                raise ValueError("Call save_plan first.")
            grid = Grid(tuple(rows))
            version = f"v{self.attempt + 1:03}"
            path = self.path / "drafts" / f"{version}.json"
            write_json(path, {"rows": grid.rows})
            self.pending = {"version": version, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            self.attempt += 1
            self.record("submit_draft", **self.pending, rows=rows, reason=reason)
            return self.pending.copy()

    def playtest(self, version):
        with self.lock:
            if not self.pending or version != self.pending["version"]:
                raise ValueError("Call solve_level with the pending draft version.")
            evidence = solve_frozen(self.path, **self.pending)
            return self.finish_playtest(evidence)

    def finish_playtest(self, evidence, task_id=None):
        with self.lock:
            if (not self.pending or evidence["run_id"] != self.path.name
                    or any(evidence[key] != value for key, value in self.pending.items())):
                raise ValueError("Solver result does not match the pending draft.")
            version = evidence["version"]
            write_json(self.path / "reports" / f"{version}.json", evidence)
            if task_id is None:
                self.record("solve_level", arguments={"version": version}, result=evidence)
            self.pending = None
            if evidence["exit_reachable"] and not evidence["keyless_exit_reachable"]:
                self.status = "tested_candidate"
            elif self.attempt == 3:
                self.status = "revision_limit"
            self.record("revise" if self.status == "running" else self.status, version=version,
                        sha256=evidence["sha256"], task_id=task_id)
            return {**evidence, "next_action": self.status if self.status != "running" else "revise"}
