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


def scripted_model(fixtures=("bypass", "valid")):
    messages = []

    def call(name, **args):
        messages.append(AIMessage(content="", tool_calls=[
            {"name": name, "args": args, "id": f"call_{len(messages)}"},
        ]))

    call("save_plan", plan="Divide the maze with a locked door. Place the key northwest of the start.")
    for index, fixture in enumerate(fixtures, 1):
        rows = json.loads((ROOT / "fixtures" / f"{fixture}.json").read_bytes())["rows"]
        reason = "Place the door in the divider." if index == 1 else "Repair the bottom-row crossing."
        call("submit_draft", rows=rows, reason=reason)
        call("solve_level", version=f"v{index:03}")
    messages.append(AIMessage(content="Playtest complete."))
    return ScriptedDesigner(responses=messages)


def scratch_backend(run):
    return FilesystemBackend(root_dir=run.path / "scratch", virtual_mode=True)


def run_designer(run, model):
    """The model chooses tools. Python owns draft identity, validation and termination."""
    @wrap_tool_call
    def validation_feedback(request, handler):
        try:
            return handler(request)
        except ValueError as error:
            if request.tool_call["name"] not in {"save_plan", "submit_draft", "solve_level"}:
                raise
            run.record("tool_error", tool=request.tool_call["name"], reason=str(error))
            return ToolMessage(content=str(error), status="error", tool_call_id=request.tool_call["id"])

    def save_plan(plan: str) -> str:
        """Save the initial design plan before submitting a draft."""
        return run.plan(plan)

    def submit_draft(rows: list[str], reason: str) -> dict:
        """Freeze five grid rows and record the design decision. Returns version and digest."""
        return run.submit(rows, reason)

    def solve_level(version: str) -> dict:
        """Playtest the pending version and return winning routes plus the next allowed action."""
        return run.playtest(version)

    try:
        with tracing_context(enabled=False):
            agent = create_deep_agent(
                model=model, tools=[save_plan, submit_draft, solve_level],
                middleware=[TodoListMiddleware(), validation_feedback], subagents=[],
                backend=scratch_backend(run),
                system_prompt=(Path(__file__).parent / "prompts/designer.md").read_text(encoding="utf-8"),
            )
            request = run.snapshot()["request"]
            for _ in agent.stream({"messages": [("user", request)]}, {"recursion_limit": 32}):
                if run.status != "running":
                    return
        reason = "Designer stopped before completing a playtest."
    except Exception as error:
        # Provider messages may echo credentials or headers. Expose the category only.
        reason = f"Designer stopped ({type(error).__name__})."
    if run.status == "running":
        run.status = "failed"
        run.record("failed", reason=reason)
