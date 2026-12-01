"""Run directories: the plan, immutable numbered drafts, reports and the ordered event log.

The graph decides which version comes next. This module only guarantees that a numbered
file, once written, never changes.
"""

import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path
from threading import Lock

from app.game.rules import Grid
from app.game.solver import solve
from app.telemetry import now

VERSION = re.compile(r"v00[1-3]")
_log_locks: dict[Path, Lock] = {}
_registry = Lock()


def encode(data) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def solve_frozen(run_path: Path, version: str, sha256: str) -> dict:
    """Check the identity of the bytes that the shared Python solver will play."""
    rows = read_draft(run_path, version, sha256)
    report = solve(Grid(rows))
    return {"run_id": run_path.name, "version": version, "sha256": sha256, **asdict(report)}


def read_draft(run_path: Path, version: str, sha256: str) -> tuple[str, ...]:
    if not VERSION.fullmatch(version):
        raise ValueError("Unknown draft version.")
    raw = (run_path / "drafts" / f"{version}.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError("Draft digest mismatch.")
    return tuple(json.loads(raw)["rows"])


class RunFiles:
    def __init__(self, path: Path):
        self.path = path
        with _registry:
            # One lock per run directory, shared by every RunFiles that writes its event log.
            self._log = _log_locks.setdefault(path.resolve(), Lock())

    @classmethod
    def create(cls, root: Path, run_id: str, metadata: dict) -> "RunFiles":
        files = cls(root / run_id)
        files.path.mkdir(parents=True)
        for folder in ("drafts", "reports", "scratch"):
            (files.path / folder).mkdir()
        (files.path / "events.jsonl").touch()
        (files.path / "request.json").write_bytes(encode({"run_id": run_id, **metadata}))
        return files

    def events(self) -> list[dict]:
        with (self.path / "events.jsonl").open("rb") as log:
            return [json.loads(line) for line in log if line.endswith(b"\n")]

    def record(self, action: str, /, **details):
        if "action" in details:
            raise ValueError("Event details cannot replace the event action.")
        line = json.dumps({"action": action, "at": now(), **details}) + "\n"
        with self._log, (self.path / "events.jsonl").open("a", encoding="utf-8") as log:
            log.write(line)

    def read_plan(self) -> str | None:
        path = self.path / "plan.md"
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def plan(self, plan: str) -> str:
        if not plan.strip():
            raise ValueError("Save a nonempty plan before drafting.")
        if not self._write_once(self.path / "plan.md", plan.encode("utf-8")):
            raise ValueError("The plan is already saved. Submit a draft.")
        self.record("save_plan", plan=plan)
        return "Plan saved. Submit the first draft."

    def freeze(self, version: str, rows) -> str:
        """Validate and store a numbered draft. Returns the SHA-256 of the stored bytes."""
        if not VERSION.fullmatch(version):
            raise ValueError("Unknown draft version.")
        raw = encode({"rows": Grid(tuple(rows)).rows})
        path = self.path / "drafts" / f"{version}.json"
        if not self._write_once(path, raw) and path.read_bytes() != raw:
            # A retried design step produced different rows. The stored version stays authoritative.
            raise ValueError(f"Draft {version} is already frozen with different rows.")
        return hashlib.sha256(raw).hexdigest()

    def write_report(self, evidence: dict) -> str:
        """Store the solver evidence for a draft. A retried playtest must reproduce it exactly."""
        path = self.path / "reports" / f"{evidence['version']}.json"
        raw = encode(evidence)
        if not self._write_once(path, raw) and path.read_bytes() != raw:
            raise ValueError(f"Report {evidence['version']} already holds different evidence.")
        return f"reports/{evidence['version']}.json"

    def read_report(self, version: str) -> dict | None:
        path = self.path / "reports" / f"{version}.json"
        return json.loads(path.read_bytes()) if path.is_file() else None

    @staticmethod
    def _write_once(path: Path, raw: bytes) -> bool:
        try:
            with path.open("xb") as file:
                file.write(raw)
            return True
        except FileExistsError:
            return False
