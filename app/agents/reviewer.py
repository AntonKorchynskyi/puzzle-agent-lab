"""A2A service for solver-backed playtests and reviewer commentary."""

import json
import time
from pathlib import Path

from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.apps import A2AStarletteApplication
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import AgentCapabilities, AgentCard, AgentSkill, DataPart, Part, TaskNotCancelableError
from a2a.utils import get_data_parts, new_agent_text_message, new_task
from a2a.utils.errors import ServerError
from langsmith import tracing_context

from app import settings, telemetry
from app.agents.review_contract import Assignment, SolverEvidence, reviewer_url
from app.tools.protocol import call_tool


async def live_comment(assignment: Assignment, review: dict) -> tuple[str, dict]:
    """The live model's note on the verdict, and the billed call record."""
    facts = {
        "assignment": assignment.model_dump(),
        "solver_evidence": review["evidence"],
        "verdict": review["verdict"],
    }
    started, started_at = time.perf_counter(), telemetry.now()
    try:
        model = settings.live_model()
        with tracing_context(enabled=False):
            response = await model.ainvoke([("system", instructions), ("user", json.dumps(facts))])
            comment = response.text.strip()
    except Exception:
        # Provider error bodies may echo credentials or request headers.
        raise RuntimeError("The live reviewer model could not explain the solver result.") from None
    if not comment:
        raise ValueError("The live reviewer model returned an empty comment.")
    name = response.response_metadata.get("model_name") or getattr(model, "model_name", None)
    name = name if isinstance(name, str) else "unknown"
    call = telemetry.record("model", name, started=started, started_at=started_at, billed=True, model=name,
                            usage=telemetry.chat_usage(response), output=comment[:240], service="reviewer")
    return comment, call


class PlaytestReviewer(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = new_task(context.message)
        await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        await updater.start_work()
        try:
            if (context.message.metadata or {}).get("skill") != "playtest":
                raise ValueError("Select the playtest skill in the message metadata.")
            data = get_data_parts(context.message.parts)
            if len(data) != 1:
                raise ValueError("Send one structured playtest assignment.")
            assignment = Assignment.model_validate(data[0])
            arguments = assignment.reference()
            started, started_at = time.perf_counter(), telemetry.now()
            result = await call_tool("solve_level", arguments)
            calls = [telemetry.record("tool", "solve_level", started=started, started_at=started_at,
                                      transport="mcp", service="reviewer", status="ok")]
            evidence = SolverEvidence.model_validate(result)
            verdict, explanation = evidence.assess(arguments)
            review = {
                **arguments, "rule_ids": assignment.rule_ids, "task_id": task.id,
                "reviewer_mode": assignment.reviewer_mode,
                "mcp_call": {"tool": "solve_level", "arguments": arguments},
                "evidence": evidence.model_dump(), "verdict": verdict, "explanation": explanation, "calls": calls,
            }
            if assignment.reviewer_mode == "live":
                review["model_comment"], call = await live_comment(assignment, review)
                calls.append(call)
        except Exception as exc:
            await updater.failed(new_agent_text_message(str(exc), task.context_id, task.id))
            return
        await updater.add_artifact([Part(root=DataPart(data=review))], name="playtest")
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise ServerError(error=TaskNotCancelableError())


instructions = (Path(__file__).parent / "prompts" / "reviewer.md").read_text(encoding="utf-8").strip()
card = AgentCard(
    name="Puzzle playtester", description="Reviews frozen maze drafts using the local solver.",
    url=reviewer_url(), version="1.0", capabilities=AgentCapabilities(),
    default_input_modes=["application/json"], default_output_modes=["application/json"],
    skills=[AgentSkill(
        id="playtest", name="Playtest a maze", tags=["maze", "solver"],
        description="Check a frozen draft for winning routes with and without the key and explain the verdict.",
    )],
)
app = A2AStarletteApplication(
    agent_card=card,
    http_handler=DefaultRequestHandler(agent_executor=PlaytestReviewer(), task_store=InMemoryTaskStore()),
).build()
