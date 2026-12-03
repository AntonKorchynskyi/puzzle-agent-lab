"""Human decisions and the publication transaction.

Every decision is bound to a run, draft version and digest. Decisions are serialized per run
with a row lock, so a double-click or a retried request reuses the recorded decision and a
stale or conflicting one is refused. A run publishes at most one draft.
"""

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.workflow.workspace import read_draft


class Decision(BaseModel):
    version: str = Field(pattern=r"^v00[1-3]$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    action: Literal["approve", "request_changes", "reject"]
    note: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def note_explains_changes(self):
        self.note = self.note.strip()
        if self.action == "request_changes" and not self.note:
            raise ValueError("Describe the change you want the designer to make.")
        return self


class StaleDecision(ValueError):
    """The decision names a draft that is not awaiting review."""


class ConflictingDecision(ValueError):
    """A different decision was already recorded for this draft."""


def _lock_run(db, run_id):
    if not db.execute("SELECT 1 FROM lab.runs WHERE run_id = %s FOR UPDATE", (run_id,)).fetchone():
        raise LookupError("Run not found.")


def record_decision(pool, run_id: str, pending: dict | None, decision: Decision) -> tuple[dict, bool]:
    """Store the decision for the pending draft. Returns the stored decision and whether it is new."""
    with pool.connection() as db, db.transaction():
        _lock_run(db, run_id)
        existing = db.execute(
            "SELECT version, sha256, action, note FROM lab.decisions WHERE run_id = %s AND version = %s",
            (run_id, decision.version),
        ).fetchone()
        if existing:
            if existing == decision.model_dump():
                return existing, False
            raise ConflictingDecision(
                f"{decision.version} already has a recorded decision ({existing['action'].replace('_', ' ')}).")
        if not pending:
            raise StaleDecision("This run is not waiting for a review decision.")
        if (pending["version"], pending["sha256"]) != (decision.version, decision.sha256):
            raise StaleDecision(f"This decision names {decision.version}, but the run is waiting on "
                                f"{pending['version']} with a different digest.")
        stored = db.execute(
            "INSERT INTO lab.decisions (run_id, version, sha256, action, note) VALUES (%s, %s, %s, %s, %s) "
            "RETURNING version, sha256, action, note",
            (run_id, decision.version, decision.sha256, decision.action, decision.note),
        ).fetchone()
        return stored, True


def decision_for(pool, run_id: str, version: str) -> dict | None:
    with pool.connection() as db:
        return db.execute(
            "SELECT version, sha256, action, note FROM lab.decisions WHERE run_id = %s AND version = %s",
            (run_id, version),
        ).fetchone()


def publish(pool, run_id: str, version: str, sha256: str) -> dict:
    """Create the run's only publication from an approval. Safe to repeat after a restart."""
    with pool.connection() as db, db.transaction():
        _lock_run(db, run_id)
        approved = db.execute(
            "SELECT 1 FROM lab.decisions WHERE run_id = %s AND version = %s AND sha256 = %s AND action = 'approve'",
            (run_id, version, sha256),
        ).fetchone()
        if not approved:
            raise StaleDecision(f"No approval is recorded for {version} with this digest.")
        db.execute(
            "INSERT INTO lab.publications (run_id, version, sha256) VALUES (%s, %s, %s) ON CONFLICT (run_id) DO NOTHING",
            (run_id, version, sha256),
        )
        published = _publication(db, run_id)
    if (published["version"], published["sha256"]) != (version, sha256):
        raise ConflictingDecision(f"This run already published {published['version']}.")
    return published


def _publication(db, run_id: str) -> dict | None:
    return db.execute(
        "SELECT version, sha256, published_at FROM lab.publications WHERE run_id = %s", (run_id,),
    ).fetchone()


def publication(pool, run_id: str) -> dict | None:
    with pool.connection() as db:
        return _publication(db, run_id)


def published_level(pool, run_path, run_id: str) -> dict:
    """The approved draft's bytes, verified against the published digest."""
    published = publication(pool, run_id)
    if not published:
        raise LookupError("This run has no approved draft to play.")
    rows = read_draft(run_path, published["version"], published["sha256"])
    return {"run_id": run_id, "version": published["version"], "sha256": published["sha256"], "rows": rows}


def latest_level(pool, root) -> dict | None:
    """The most recently approved draft whose run lives under this workspace root, or None.

    Approving a newer draft replaces the one the play page shows. Runs from another workspace
    root can share the database, so they are skipped, as in Runner.recover().
    """
    with pool.connection() as db:
        rows = db.execute(
            "SELECT run_id FROM lab.publications ORDER BY published_at DESC, run_id DESC",
        ).fetchall()
    for row in rows:
        if (root / row["run_id"]).is_dir():
            return published_level(pool, root / row["run_id"], row["run_id"])
    return None
