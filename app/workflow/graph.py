"""The outer workflow: design, playtest, revise, human review, publish, and terminal branches.

LangGraph checkpoints the state after every node in PostgreSQL under thread_id = run_id. A run
that pauses for human review can be reopened after a restart without calling a model, and
resuming it continues from the same interrupt.
"""

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from typing import TypedDict
from uuid import uuid4

from langchain_core.messages import AnyMessage
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app import telemetry
from app.agents import designer
from app.agents.review_contract import SolverEvidence
from app.workflow import publication
from app.workflow.publication import ConflictingDecision, Decision, StaleDecision
from app.workflow.workspace import RunFiles, read_draft, solve_frozen

MAX_DRAFTS = 3  # The initial draft plus two revisions, shared by playtest failures and change requests.
log = logging.getLogger(__name__)


class RunState(TypedDict, total=False):
    run_id: str
    request: str
    mode: str
    script: str
    reviewed: bool
    messages: list[AnyMessage]
    rule_ids: list[str]
    attempt: int
    draft: dict | None
    report: dict | None
    feedback: str | None
    decision: dict | None
    outcome: str | None
    reason: str | None


def run_record(pool, run_id: str) -> dict | None:
    with pool.connection() as db:
        return db.execute(
            "SELECT run_id, request, mode, script, reviewed, created_at FROM lab.runs WHERE run_id = %s", (run_id,),
        ).fetchone()


def delegate_playtest(files: RunFiles, state: RunState) -> tuple[dict, dict]:
    """Assign the frozen draft to the A2A reviewer and return its verified evidence and artifact."""
    from app.agents.review_client import delegate_review
    from app.tools.protocol import describe

    draft = state["draft"]
    assignment = {**draft, "run_id": state["run_id"], "request": state["request"],
                  "reviewer_mode": state["mode"], "rule_ids": state["rule_ids"]}
    files.record("review_assignment", **assignment)
    started, started_at = time.perf_counter(), telemetry.now()
    try:
        artifact = asyncio.run(delegate_review(assignment))
    except Exception as error:
        files.record("call", **telemetry.record("delegation", "playtest", started=started, started_at=started_at,
                                                error=error, version=draft["version"]))
        raise designer.ServiceFailure(f"A2A review of {draft['version']} failed: {describe(error)}") from error
    task = artifact["task_id"]
    files.record("call", **telemetry.record("delegation", "playtest", started=started, started_at=started_at,
                                            transport="a2a", task_id=task, version=draft["version"]))
    files.record("review_tool", task_id=task, version=draft["version"],
                 arguments=artifact["mcp_call"]["arguments"], result=artifact["evidence"])
    files.record("review_artifact", task_id=task, **assignment, verdict=artifact["verdict"],
                 explanation=artifact["explanation"], model_comment=artifact.get("model_comment"),
                 calls=artifact.get("calls") or [])
    return artifact["evidence"], artifact


def build_graph(records, root: Path) -> StateGraph:
    def files_for(state) -> RunFiles:
        return RunFiles(root / state["run_id"])

    def design(state: RunState):
        update = designer.design_round(files_for(state), state)
        draft = update["draft"]
        with records.connection() as db:
            db.execute(
                "INSERT INTO lab.drafts (run_id, version, sha256) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                (state["run_id"], draft["version"], draft["sha256"]),
            )
        return {**update, "attempt": state["attempt"] + 1, "report": None, "feedback": None, "decision": None}

    def playtest(state: RunState):
        files, draft = files_for(state), state["draft"]
        if state["reviewed"]:
            evidence, artifact = delegate_playtest(files, state)
        else:
            with telemetry.timed("tool", "solve_level", lambda call: files.record("call", **call), status="ok"):
                evidence = solve_frozen(files.path, **draft)
            files.record("solve_level", arguments={"version": draft["version"]}, result=evidence)
            artifact = {"task_id": None}
        if (evidence["run_id"], evidence["version"], evidence["sha256"]) != (state["run_id"], draft["version"], draft["sha256"]):
            raise ValueError("Solver evidence does not match the pending draft.")
        verdict, explanation = SolverEvidence.model_validate(evidence).assess(
            {"run_id": state["run_id"], **draft})
        files.write_report(evidence)
        with records.connection() as db:
            db.execute("""
                INSERT INTO lab.reviews (run_id, version, sha256, task_id, verdict) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (run_id, version) DO UPDATE SET task_id = EXCLUDED.task_id, reviewed_at = now()
            """, (state["run_id"], draft["version"], draft["sha256"], artifact["task_id"], verdict))
        if verdict == "pass":
            files.record("tested_candidate", **draft, task_id=artifact["task_id"])
        return {"report": {**draft, "verdict": verdict, "explanation": explanation, "task_id": artifact["task_id"],
                           "model_comment": artifact.get("model_comment")}}

    def revise(state: RunState):
        draft, decision, report = state["draft"], state["decision"], state["report"]
        left = MAX_DRAFTS - state["attempt"]
        budget = f"Submit a repaired grid as v{state['attempt'] + 1:03}. Revisions left, including this one: {left}."
        if decision:
            feedback = f"The human reviewer requested changes to {draft['version']}: {decision['note']} {budget}"
            files_for(state).record("revise", **draft, note=decision["note"])
        else:
            comment = f" Reviewer note: {report['model_comment']}" if report.get("model_comment") else ""
            feedback = f"The playtest of {draft['version']} failed. {report['explanation']}{comment} {budget}"
            files_for(state).record("revise", **draft, task_id=report["task_id"])
        return {"feedback": feedback}

    def human_review(state: RunState):
        # LangGraph re-enters this node on resume, so it only reads before pausing.
        draft = state["draft"]
        decision = interrupt({"run_id": state["run_id"], **draft, "report": f"reports/{draft['version']}.json"})
        if (decision.get("version"), decision.get("sha256")) != (draft["version"], draft["sha256"]):
            raise StaleDecision("The decision does not match the draft awaiting review.")
        return {"decision": decision}

    def publish(state: RunState):
        draft = state["draft"]
        publication.publish(records, state["run_id"], draft["version"], draft["sha256"])
        files_for(state).record("published", **draft)
        return {"outcome": "published"}

    def rejected(state: RunState):
        files_for(state).record("rejected", **state["draft"], note=state["decision"]["note"])
        return {"outcome": "rejected"}

    def revision_limit(state: RunState):
        reason = ("Changes were requested after the last allowed draft." if state.get("decision")
                  else "The last allowed draft failed its playtest.")
        files_for(state).record("revision_limit", **state["draft"], reason=reason)
        return {"outcome": "revision_limit", "reason": reason}

    def after_playtest(state: RunState):
        if state["report"]["verdict"] == "pass":
            return "human_review"
        return "revise" if state["attempt"] < MAX_DRAFTS else "revision_limit"

    def after_review(state: RunState):
        action = state["decision"]["action"]
        if action == "approve":
            return "publish"
        if action == "reject":
            return "rejected"
        return "revise" if state["attempt"] < MAX_DRAFTS else "revision_limit"

    def traced(node):
        """Record each graph node's duration and outcome in the run timeline."""
        def run(state: RunState):
            started, started_at = time.perf_counter(), telemetry.now()
            details = {"attempt": state.get("attempt")}
            try:
                update = node(state)
            except GraphInterrupt:
                details["status"] = "paused"
                raise
            except Exception as error:
                details["error"] = error
                raise
            finally:
                error = details.pop("error", None)
                files_for(state).record("call", **telemetry.record(
                    "node", node.__name__, started=started, started_at=started_at, error=error,
                    status=details.pop("status", "error" if error else "ok"), **details))
            return update
        return run

    graph = StateGraph(RunState)
    for node in (design, playtest, revise, human_review, publish, rejected, revision_limit):
        graph.add_node(node.__name__, traced(node))
    graph.add_edge(START, "design")
    graph.add_edge("design", "playtest")
    graph.add_conditional_edges("playtest", after_playtest, ["human_review", "revise", "revision_limit"])
    graph.add_edge("revise", "design")
    graph.add_conditional_edges("human_review", after_review, ["publish", "rejected", "revise", "revision_limit"])
    for terminal in ("publish", "rejected", "revision_limit"):
        graph.add_edge(terminal, END)
    return graph


def stop_reason(error: Exception) -> str:
    if isinstance(error, (designer.ServiceFailure, ValueError, LookupError)):
        return str(error)
    # Provider messages may echo credentials or headers. Expose the category only.
    return f"Workflow stopped ({type(error).__name__})."


class Runner:
    """Executes run threads in the background and reads their state from checkpoints."""

    def __init__(self, storage, root: Path, workers: int = 4):
        self.records = storage.records
        self.root = root
        self.graph = build_graph(self.records, root).compile(checkpointer=storage.checkpointer)
        self.executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="puzzle-run")
        self.active: set[str] = set()
        self.lock = Lock()

    @staticmethod
    def config(run_id: str) -> dict:
        return {"configurable": {"thread_id": run_id}, "recursion_limit": 40}

    @staticmethod
    def initial_state(run: dict) -> RunState:
        return {"run_id": run["run_id"], "request": run["request"], "mode": run["mode"], "script": run["script"],
                "reviewed": run["reviewed"], "messages": [], "rule_ids": [], "attempt": 0, "draft": None,
                "report": None, "feedback": None, "decision": None, "outcome": None, "reason": None}

    def create(self, request: str, mode: str, script: str, reviewed: bool):
        run_id = uuid4().hex
        with self.records.connection() as db:
            run = db.execute(
                "INSERT INTO lab.runs (run_id, request, mode, script, reviewed) VALUES (%s, %s, %s, %s, %s) "
                "RETURNING run_id, request, mode, script, reviewed",
                (run_id, request, mode, script, reviewed),
            ).fetchone()
        RunFiles.create(self.root, run_id, {"request": request, "mode": mode, "script": script, "reviewed": reviewed})
        return run_id, self.submit(run_id, self.initial_state(run))

    def submit(self, run_id: str, payload):
        """Start or continue one run's thread. A run executes in at most one worker at a time."""
        with self.lock:
            if run_id in self.active:
                return None
            self.active.add(run_id)
        return self.executor.submit(self._execute, run_id, payload)

    def _execute(self, run_id: str, payload):
        try:
            self.graph.invoke(payload, self.config(run_id))
        except Exception as error:
            log.warning("Run %s stopped: %s", run_id, type(error).__name__)
            log.debug("Run %s traceback", run_id, exc_info=True)
            RunFiles(self.root / run_id).record("stopped", reason=stop_reason(error))
        finally:
            with self.lock:
                self.active.discard(run_id)

    def snapshot(self, run_id: str):
        return self.graph.get_state(self.config(run_id))

    @staticmethod
    def pending(snapshot) -> dict | None:
        return snapshot.interrupts[0].value if snapshot.interrupts else None

    def status(self, run_id: str, snapshot) -> str:
        if run_id in self.active:
            return "running"
        if snapshot.interrupts:
            return "awaiting_review"
        return snapshot.values.get("outcome") or "stopped"

    def view(self, run_id: str) -> dict:
        run = run_record(self.records, run_id)
        if not run:
            raise LookupError("Run not found.")
        files = RunFiles(self.root / run_id)
        snapshot = self.snapshot(run_id)
        state = snapshot.values
        pending = self.pending(snapshot)
        attempt = state.get("attempt", 0)
        review = None
        if pending:
            review = {
                "version": pending["version"], "sha256": pending["sha256"],
                "rows": read_draft(files.path, pending["version"], pending["sha256"]),
                "report": files.read_report(pending["version"]),
                "decision": publication.decision_for(self.records, run_id, pending["version"]),
            }
        events = files.events()
        return {
            **{key: run[key] for key in ("run_id", "request", "mode", "script", "reviewed")},
            "status": self.status(run_id, snapshot), "attempt": attempt,
            "revisions_left": MAX_DRAFTS - attempt, "reason": state.get("reason"),
            "plan": files.read_plan(), "events": events, "usage": telemetry.summarize(events), "review": review,
            "publication": publication.publication(self.records, run_id),
        }

    def decide(self, run_id: str, decision: Decision) -> tuple[dict, bool]:
        pending = self.pending(self.snapshot(run_id))
        stored, created = publication.record_decision(self.records, run_id, pending, decision)
        if created:
            RunFiles(self.root / run_id).record("decision", version=stored["version"], sha256=stored["sha256"],
                                                choice=stored["action"], note=stored["note"])
        if pending and pending["version"] == stored["version"]:
            # A repeated submission also resumes a run whose recorded decision was never applied.
            self.submit(run_id, Command(resume=stored))
        return stored, created

    def resume(self, run_id: str):
        """Continue a run that stopped on an error or a restart, from its last checkpoint."""
        run = run_record(self.records, run_id)
        if not run:
            raise LookupError("Run not found.")
        snapshot = self.snapshot(run_id)
        if self.status(run_id, snapshot) != "stopped":
            raise ConflictingDecision("Only a stopped run can be resumed.")
        RunFiles(self.root / run_id).record("resumed")
        return self.submit(run_id, None if snapshot.created_at else self.initial_state(run))

    def recover(self) -> list:
        """Apply decisions that were recorded before a restart but never reached the graph."""
        with self.records.connection() as db:
            # Each run's latest decision. Its publication may already exist if the process died
            # after that transaction but before the graph saved its checkpoint.
            rows = db.execute("""
                SELECT d.run_id, d.version, d.sha256, d.action, d.note FROM lab.decisions d
                WHERE NOT EXISTS (SELECT 1 FROM lab.drafts x WHERE x.run_id = d.run_id AND x.version > d.version)
            """).fetchall()
        futures = []
        for row in rows:
            run_id = row.pop("run_id")
            if not (self.root / run_id).is_dir():
                continue  # Another workspace root owns this run.
            pending = self.pending(self.snapshot(run_id))
            if pending and (pending["version"], pending["sha256"]) == (row["version"], row["sha256"]):
                futures.append(self.submit(run_id, Command(resume=row)))
        return [future for future in futures if future]

    def shutdown(self):
        self.executor.shutdown(wait=False, cancel_futures=True)
