"""The Deep Agents designer. Each graph visit runs one design round that ends with a frozen draft."""

import asyncio
import json
from pathlib import Path

from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend
from langchain.agents.middleware import TodoListMiddleware, wrap_tool_call
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langsmith import tracing_context

from app.settings import ROOT, live_model

DEMO_REQUEST = "Make a maze where I must collect the key before reaching the exit."


def fixture_rows(name: str) -> list[str]:
    return json.loads((ROOT / "fixtures" / f"{name}.json").read_bytes())["rows"]


# Repeatable drafts for each scripted demo, one per design round.
SCRIPTS = {
    "repair": (
        (fixture_rows("bypass"), "Place the door in the divider."),
        (fixture_rows("valid"), "Repair the bottom-row crossing."),
        ([".K#..", "..#.#", "P.D.E", "..#..", "#.#.."], "Apply the reviewer's note and wall off the southwest corner."),
    ),
    "limit": (
        (fixture_rows("bypass"), "Place the door in the divider."),
        (fixture_rows("unreachable"), "Wall off the approach to the exit."),
        ([".K#.#", "..#.#", "P.D.E", "..#..", "....."], "Close the northeast corner."),
    ),
}


class ScriptedDesigner(FakeMessagesListChatModel):
    """Prewritten tool decisions for the offline walkthrough."""

    def bind_tools(self, tools, **kwargs):
        return self


def scripted_round(script: str, attempt: int, *, reviewed: bool, request: str = DEMO_REQUEST) -> ScriptedDesigner:
    """The scripted designer's choices for one round. Derived from the round, so restarts repeat them."""
    messages = []

    def call(name, **args):
        messages.append(AIMessage(content="", tool_calls=[
            {"name": name, "args": args, "id": f"call_{attempt}_{len(messages)}"},
        ]))

    if attempt == 0:
        if reviewed:
            call("search_rules", query=request)
        call("save_plan", plan="Divide the maze with a locked door. Place the key northwest of the start.")
    rows, reason = SCRIPTS[script][attempt]
    call("submit_draft", rows=rows, reason=reason)
    messages.append(AIMessage(content="Draft submitted."))
    return ScriptedDesigner(responses=messages)


def designer_model(state):
    if state["mode"] == "live":
        return live_model()
    return scripted_round(state["script"], state["attempt"], reviewed=state["reviewed"], request=state["request"])


def scratch_backend(files):
    return FilesystemBackend(root_dir=files.path / "scratch", virtual_mode=True)


class ServiceFailure(RuntimeError):
    """A user-facing failure whose message contains no credentials."""


def system_prompt(reviewed: bool) -> str:
    prompt = (Path(__file__).parent / "prompts/designer.md").read_text(encoding="utf-8")
    return prompt.format(retrieval_instruction=(
        "First call search_rules with the user's request and use the returned passages. " if reviewed else ""))


def design_round(files, state) -> dict:
    """Run the designer until it freezes the next numbered draft. Python owns numbering and validation."""
    reviewed = state["reviewed"]
    version = f"v{state['attempt'] + 1:03}"
    rule_ids = list(state.get("rule_ids") or [])
    submitted = {}

    @wrap_tool_call
    def validation_feedback(request, handler):
        try:
            return handler(request)
        except ValueError as error:
            if request.tool_call["name"] not in {"save_plan", "submit_draft"}:
                raise
            files.record("tool_error", tool=request.tool_call["name"], reason=str(error))
            return ToolMessage(content=str(error), status="error", tool_call_id=request.tool_call["id"])

    def save_plan(plan: str) -> str:
        """Save the initial design plan before submitting the first draft."""
        if reviewed and not rule_ids:
            raise ValueError("Retrieve the relevant rule passages with search_rules first.")
        return files.plan(plan)

    def submit_draft(rows: list[str], reason: str) -> dict:
        """Freeze five grid rows and record the design decision. Returns the version and digest."""
        if submitted:
            raise ValueError(f"{version} is already submitted. The workflow will playtest it.")
        if files.read_plan() is None:
            raise ValueError("Call save_plan first.")
        sha256 = files.freeze(version, rows)
        submitted.update(version=version, sha256=sha256)
        files.record("submit_draft", version=version, sha256=sha256, rows=list(rows), reason=reason)
        return {"version": version, "sha256": sha256, "next": "The workflow will playtest this draft."}

    def search_rules(query: str) -> list[dict]:
        """Retrieve relevant passages from the local rulebook through MCP."""
        from app.tools.protocol import call_tool, describe

        try:
            passages = asyncio.run(call_tool("search_rules", {"query": query}))["passages"]
            if not passages:
                raise RuntimeError("Empty rulebook")
        except Exception as error:
            raise ServiceFailure(f"MCP search_rules failed: {describe(error)}") from error
        rule_ids[:] = [p["id"] for p in passages]
        files.record("search_rules", query=query, passages=passages)
        return passages

    if state["attempt"] == 0:
        messages = [HumanMessage(state["request"])]
    else:
        messages = [*state["messages"], HumanMessage(state["feedback"])]
    with tracing_context(enabled=False):
        agent = create_deep_agent(
            model=designer_model(state),
            tools=[save_plan, submit_draft] + ([search_rules] if reviewed else []),
            middleware=[TodoListMiddleware(), validation_feedback], subagents=[],
            backend=scratch_backend(files), system_prompt=system_prompt(reviewed),
        )
        for values in agent.stream({"messages": messages}, {"recursion_limit": 24}, stream_mode="values"):
            messages = values["messages"]
            if submitted:
                break
    if not submitted:
        raise ServiceFailure(f"The designer ended its turn without submitting {version}.")
    return {"messages": messages, "rule_ids": rule_ids, "draft": dict(submitted)}
