"""Step 2, Understand (agent): one model turn.

Understand is laid out as nodes, not one Python loop, because a turn can end in a pause for the store manager.
Its messages live in the workflow state, exactly as the API returned them, and are only appended to.
It has the data read tools and the ask tool, and no knowledge tools, so it cannot suggest a fix.
"""

from __future__ import annotations

from typing import Any

from agent_suite.domain.models import RunMode, UnderstandForm
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.state import WorkflowState
from agent_suite.engine.tools.ask_tool import ask_tool_definition
from agent_suite.engine.tools.read_tools import UNDERSTAND_READ_TOOLS, definitions
from agent_suite.engine.views import as_block, lookups_view, model_ticket_view
from agent_suite.services.llm_gateway import LlmRequest, StepMeter
from agent_suite.services.prompts import load_prompt

INTERACTIVE_NOTE = "Run mode: interactive. The store manager can answer questions on screen."
ONE_PASS_NOTE = (
    "Run mode: one-pass. Nobody can answer questions in this run. Work from what the ticket and the lookups "
    "state. If you would still ask something, the ask tool records it as a question you would have asked."
)


def understand_tools() -> list[dict[str, Any]]:
    return [*definitions(UNDERSTAND_READ_TOOLS), ask_tool_definition()]


def first_message(state: WorkflowState, deps: RunDeps) -> dict[str, Any]:
    assert state.ticket is not None and state.lookups is not None
    ticket = model_ticket_view(state.ticket, state.hide_history, deps.config.limits.description_chars)
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": as_block("ticket", ticket)},
            {"type": "text", "text": as_block("lookups", lookups_view(state.lookups))},
            {"type": "text", "text": INTERACTIVE_NOTE if state.mode == RunMode.INTERACTIVE else ONE_PASS_NOTE},
        ],
    }


def pass_start_monotonic(state: WorkflowState, deps: RunDeps) -> float:
    """One Understand pass runs from the start of the run, or from an answer, to the next pause or the record."""
    elapsed = max(0.0, deps.clock.now().timestamp() - state.pass_started_at) if state.pass_started_at else 0.0
    return deps.clock.monotonic() - elapsed


@step_node("understand")
async def understand_turn(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    messages = list(state.understand_messages) or [first_message(state, deps)]
    turn = state.understand_turns + 1
    step = deps.config.step("understand")
    request = LlmRequest(
        step="understand",
        call_no=turn,
        prompt=load_prompt("understand", step.prompt_version),
        messages=messages,
        tools=understand_tools(),
        output_model=UnderstandForm,
    )
    response = await deps.gateway.call(
        request, deps.budget(state.run_id, "understand", meter, pass_start_monotonic(state, deps))
    )
    messages = [*messages, {"role": "assistant", "content": response.content}]
    update: dict[str, Any] = {"understand_messages": messages, "understand_turns": turn}
    if response.tool_uses:
        names = [block["name"] for block in response.tool_uses]
        update.update({"route": "tools", SUMMARY: f"Turn {turn}: the agent calls {', '.join(names)}"})
    else:
        form = response.parsed
        assert isinstance(form, UnderstandForm)
        record = state.record.model_copy(update={"form": form})
        update.update(
            {
                "record": record,
                "route": "complete",
                SUMMARY: f"Turn {turn}: ticket record returned. {form.one_line_summary}",
                DETAIL: {"form": form.model_dump()},
            }
        )
    return update
