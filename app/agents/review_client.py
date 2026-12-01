"""Delegate a single immutable draft to the reviewer's advertised A2A skill."""

from uuid import uuid4

from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.types import DataPart, Message, Part, Role, Task, TaskState
from a2a.utils import get_data_parts, get_message_text
from httpx import AsyncClient

from app.agents.review_contract import Assignment, SolverEvidence, reviewer_url


def completed_review(task: Task, assignment: Assignment) -> dict:
    if task.status.state != TaskState.completed:
        reason = get_message_text(task.status.message) if task.status.message else "No review artifact."
        raise RuntimeError(f"A2A task {task.id} {task.status.state.value}: {reason}")
    reviews = [
        data for artifact in task.artifacts or [] if artifact.name == "playtest"
        for data in get_data_parts(artifact.parts)
    ]
    if len(reviews) != 1:
        raise ValueError(f"A2A task {task.id} must return one playtest artifact.")
    review = reviews[0]
    ref = assignment.reference()
    expected = {**ref, "rule_ids": assignment.rule_ids, "task_id": task.id, "reviewer_mode": assignment.reviewer_mode}
    if any(review.get(key) != value for key, value in expected.items()):
        raise ValueError(f"A2A task {task.id} returned an artifact for a different assignment.")
    if review.get("mcp_call") != {"tool": "solve_level", "arguments": ref}:
        raise ValueError(f"A2A task {task.id} returned a mismatched MCP call.")
    evidence = SolverEvidence.model_validate(review.get("evidence"))
    verdict, _ = evidence.assess(ref)
    explanation = review.get("explanation")
    if review.get("verdict") != verdict or not isinstance(explanation, str) or not explanation.strip():
        raise ValueError(f"A2A task {task.id} returned an invalid verdict or explanation.")
    if assignment.reviewer_mode == "live":
        comment = review.get("model_comment")
        if not isinstance(comment, str) or not comment.strip():
            raise ValueError(f"A2A task {task.id} returned no live reviewer comment.")
    return review


async def delegate_review(assignment: dict) -> dict:
    parsed = Assignment.model_validate(assignment)
    # Allow the MCP call and the live explanation to finish in the blocking A2A request.
    async with AsyncClient(timeout=240) as http:
        card = await A2ACardResolver(http, reviewer_url()).get_agent_card()
        if not any(skill.id == "playtest" for skill in card.skills):
            raise ValueError("The A2A reviewer does not advertise the playtest skill.")
        client = ClientFactory(ClientConfig(httpx_client=http, streaming=False)).create(card)
        message = Message(
            message_id=uuid4().hex, role=Role.user, metadata={"skill": "playtest"},
            parts=[Part(root=DataPart(data=assignment))],
        )
        async for event in client.send_message(message):
            if isinstance(event, Message):
                raise ValueError("The A2A reviewer returned a message without a task.")
            task, _ = event
            return completed_review(task, parsed)
    raise ValueError("The A2A reviewer returned no task.")
