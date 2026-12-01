import asyncio
import json
from pathlib import Path

from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend
from langchain.agents.middleware import TodoListMiddleware, wrap_tool_call
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langsmith import tracing_context

from app.settings import ROOT


class ScriptedDesigner(FakeMessagesListChatModel):
    """Prewritten tool decisions for the offline walkthrough."""

    def bind_tools(self, tools, **kwargs):
        return self


def scripted_model(fixtures=("bypass", "valid"), *, reviewed=False, request="Make a maze where I must collect the key before reaching the exit."):
    messages = []

    def call(name, **args):
        messages.append(AIMessage(content="", tool_calls=[
            {"name": name, "args": args, "id": f"call_{len(messages)}"},
        ]))

    if reviewed:
        call("search_rules", query=request)
    call("save_plan", plan="Divide the maze with a locked door. Place the key northwest of the start.")
    for index, fixture in enumerate(fixtures, 1):
        rows = json.loads((ROOT / "fixtures" / f"{fixture}.json").read_bytes())["rows"]
        reason = "Place the door in the divider." if index == 1 else "Repair the bottom-row crossing."
        call("submit_draft", rows=rows, reason=reason)
        call("delegate_review" if reviewed else "solve_level", version=f"v{index:03}")
    messages.append(AIMessage(content="Playtest complete."))
    return ScriptedDesigner(responses=messages)


def scratch_backend(run):
    return FilesystemBackend(root_dir=run.path / "scratch", virtual_mode=True)


class ServiceFailure(RuntimeError):
    """A user-facing service failure that contains no credentials."""


def run_designer(run, model, *, reviewed=False):
    """The model chooses tools. Python owns draft identity, validation and termination."""
    @wrap_tool_call
    def validation_feedback(request, handler):
        try:
            return handler(request)
        except ValueError as error:
            if request.tool_call["name"] not in {"save_plan", "submit_draft", "solve_level", "delegate_review"}:
                raise
            run.record("tool_error", tool=request.tool_call["name"], reason=str(error))
            return ToolMessage(content=str(error), status="error", tool_call_id=request.tool_call["id"])

    def save_plan(plan: str) -> str:
        """Save the initial design plan before submitting a draft."""
        if reviewed and not rule_ids:
            raise ValueError("Retrieve the relevant rule passages with search_rules first.")
        return run.plan(plan)

    def submit_draft(rows: list[str], reason: str) -> dict:
        """Freeze five grid rows and record the design decision. Returns version and digest."""
        return run.submit(rows, reason)

    def solve_level(version: str) -> dict:
        """Playtest the pending version and return winning routes plus the next allowed action."""
        return run.playtest(version)

    rule_ids = []

    def search_rules(query: str) -> list[dict]:
        """Retrieve relevant passages from the local rulebook through MCP."""
        from app.tools.protocol import call_tool, describe

        try:
            passages = asyncio.run(call_tool("search_rules", {"query": query}))["passages"]
            if not passages:
                raise RuntimeError("Empty rulebook")
            rule_ids[:] = [p["id"] for p in passages]
        except Exception as error:
            raise ServiceFailure(f"MCP search_rules failed: {describe(error)}") from error
        run.record("search_rules", query=query, passages=passages)
        return passages

    def delegate_review(version: str) -> dict:
        """Assign the frozen draft to the separate A2A reviewer and return its playtest evidence."""
        from app.agents.review_client import delegate_review as send_assignment
        from app.tools.protocol import describe

        with run.lock:
            if not run.pending or version != run.pending["version"]:
                raise ValueError("Request a review of the pending version.")
            assignment = {**run.pending, "run_id": run.path.name, "request": request,
                          "reviewer_mode": metadata["mode"], "rule_ids": list(rule_ids)}
            run.record("review_assignment", **assignment)
            try:
                artifact = asyncio.run(send_assignment(assignment))
            except Exception as error:
                raise ServiceFailure(f"A2A review of {version} failed: {describe(error)}") from error
            task = artifact["task_id"]
            run.record("review_tool", task_id=task, version=version, arguments=artifact["mcp_call"]["arguments"],
                       result=artifact["evidence"])
            run.record("review_artifact", task_id=task, **assignment, verdict=artifact["verdict"],
                       explanation=artifact["explanation"], model_comment=artifact.get("model_comment"))
            result = run.finish_playtest(artifact["evidence"], task)
            return {**result, "task_id": task, "verdict": artifact["verdict"],
                    "explanation": artifact["explanation"], "model_comment": artifact.get("model_comment")}

    try:
        with tracing_context(enabled=False):
            prompt = (Path(__file__).parent / "prompts/designer.md").read_text(encoding="utf-8")
            prompt = prompt.format(
                retrieval_instruction="First call search_rules with the user's request and use the returned passages. " if reviewed else "",
                playtest_tool="delegate_review" if reviewed else "solve_level",
            )
            agent = create_deep_agent(
                model=model, tools=[save_plan, submit_draft] + ([search_rules, delegate_review] if reviewed else [solve_level]),
                middleware=[TodoListMiddleware(), validation_feedback], subagents=[],
                backend=scratch_backend(run),
                system_prompt=prompt,
            )
            metadata = run.snapshot()
            request = metadata["request"]
            for _ in agent.stream({"messages": [("user", request)]}, {"recursion_limit": 32}):
                if run.status != "running":
                    return
        reason = "Designer stopped before completing a playtest."
    except ServiceFailure as error:
        reason = str(error)
    except Exception as error:
        # Provider messages may echo credentials or headers. Expose the category only.
        reason = f"Designer stopped ({type(error).__name__})."
    if run.status == "running":
        run.status = "failed"
        run.record("failed", reason=reason)
