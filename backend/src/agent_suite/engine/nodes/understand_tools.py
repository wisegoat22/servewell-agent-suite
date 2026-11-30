"""Step 2, Understand (agent): run the tools the agent asked for in its last turn.

Read tools run first. When the agent also asked the store manager something, their results wait in the state,
and every tool result goes back in one message after the answer arrives (the API needs a result for every tool
call of a turn). Code enforces the limits: six read calls, three rounds, three questions, two to five choices,
eight model turns, and the conversation's prompt size. The questions themselves are written by code
(guardrails/question_check.py): the agent only names the facts.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from agent_suite.db.models import QuestionRoundRow
from agent_suite.domain.exceptions import ToolNotAllowedError
from agent_suite.domain.models import AskInput, QuestionRoundRecord, RunMode
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.guardrails.question_check import answered_facts, build_questions
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.nodes.lookups import tool_context
from agent_suite.engine.state import PendingAsk, WorkflowState
from agent_suite.engine.tools.ask_tool import ASK_TOOL, NO_ANSWER_ONE_PASS, ROUND_LIMIT_REACHED
from agent_suite.engine.tools.read_tools import render_result, validate_input
from agent_suite.services.llm_gateway import CHARS_PER_TOKEN, StepMeter

READ_LIMIT_REACHED = "The limit of lookups for this run is reached. Return the UnderstandForm with what you have."
LAST_TURN = "This is your last turn. Do not call any tool. Return the UnderstandForm now with what you have."
SIZE_LIMIT_REACHED = (
    "Not added: the conversation reached its size limit. Return the UnderstandForm now with what you have."
)


def tool_result(tool_use_id: str, text: str, is_error: bool = False) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": tool_use_id, "content": text}
    if is_error:
        block["is_error"] = True
    return block


def conversation_tokens(messages: list[dict[str, Any]]) -> int:
    return int(len(json.dumps(messages, default=str)) / CHARS_PER_TOKEN)


async def save_round(deps: RunDeps, state: WorkflowState, round_record: QuestionRoundRecord) -> None:
    async with deps.sessionmaker() as session:
        session.add(
            QuestionRoundRow(
                run_id=state.run_id,
                round_no=round_record.round_no,
                from_step=round_record.from_step,
                questions=[q.model_dump() for q in round_record.questions],
                answers=[],
                mode=round_record.mode,
                screen_id=round_record.screen_id or None,
                asked_at=deps.clock.now(),
            )
        )
        await session.commit()


@step_node("understand")
async def understand_tools(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    limits = deps.config.limits
    last = state.understand_messages[-1]
    tool_uses = [block for block in last["content"] if block.get("type") == "tool_use"]
    tools = deps.tools(tool_context(state))
    results: list[dict[str, Any]] = []
    read_calls = state.understand_read_calls
    notes: list[str] = []
    ask_block: dict[str, Any] | None = None

    for block in tool_uses:
        if block["name"] == ASK_TOOL:
            ask_block = block
            continue
        if read_calls >= limits.understand_read_tool_calls:
            results.append(tool_result(block["id"], READ_LIMIT_REACHED))
            notes.append(f"Read-tool limit reached; {block['name']} not run.")
            continue
        arguments = validate_input(block["name"], block.get("input"))
        if isinstance(arguments, str):
            results.append(tool_result(block["id"], arguments, is_error=True))
            continue
        read_calls += 1
        try:
            value = await tools.call("understand", block["name"], arguments)
        except ToolNotAllowedError as exc:
            results.append(tool_result(block["id"], str(exc), is_error=True))
            continue
        text, cut = render_result(value, limits.tool_result_tokens)
        if cut:
            notes.append(f"The result of {block['name']} was cut at the size limit.")
        results.append(tool_result(block["id"], text))

    update: dict[str, Any] = {"understand_read_calls": read_calls}
    rounds_used = state.question_rounds_used
    record = state.record

    if ask_block is not None:
        ask_text: str | None = None
        if rounds_used >= limits.question_rounds:
            ask_text = ROUND_LIMIT_REACHED
            notes.append("A fourth question round was refused.")
            await tools.record_external("understand", ASK_TOOL, {"refused": "round limit"}, "refused: round limit")
        else:
            try:
                asked = AskInput.model_validate(ask_block.get("input"))
            except ValidationError:
                asked = AskInput(questions=[], settled_device="")
            check = build_questions(
                asked.questions,
                lookups=state.lookups,
                record=record,
                already_answered=answered_facts(record, record.form),
                max_questions=limits.questions_per_round,
                max_choices=limits.choices_max,
                settled_device=asked.settled_device,
            )
            notes.extend(check.notes)
            if not check.kept:
                ask_text = " ".join(check.notes) or "No question was valid, so nothing was asked."
            else:
                round_no = rounds_used + 1
                await tools.record_external(
                    "understand", ASK_TOOL, {"round": round_no, "questions": len(check.kept)}, f"round {round_no}"
                )
                if state.mode == RunMode.ONE_PASS:
                    round_record = QuestionRoundRecord(round_no=round_no, questions=check.kept, mode="would_ask")
                    await save_round(deps, state, round_record)
                    record = record.model_copy(update={"rounds": [*record.rounds, round_record]})
                    rounds_used = round_no
                    ask_text = NO_ANSWER_ONE_PASS + (" " + " ".join(check.notes) if check.notes else "")
                else:
                    screen_id = f"{state.run_id}-S{state.screen_seq + 1}"
                    round_record = QuestionRoundRecord(
                        round_no=round_no, questions=check.kept, mode="asked", screen_id=screen_id
                    )
                    await save_round(deps, state, round_record)
                    update.update(
                        {
                            "pending_ask": PendingAsk(
                                tool_use_id=ask_block["id"], round_no=round_no, questions=check.kept, notes=check.notes
                            ),
                            "pending_tool_results": results,
                            "record": record.model_copy(update={"rounds": [*record.rounds, round_record]}),
                            "route": "ask",
                            SUMMARY: f"Question round {round_no} for the store manager: {len(check.kept)} question(s)",
                            DETAIL: {"questions": [q.model_dump() for q in check.kept], "notes": notes},
                        }
                    )
                    return update
        results.append(tool_result(ask_block["id"], ask_text or ""))

    content: list[dict[str, Any]] = list(results)
    if (
        conversation_tokens([*state.understand_messages, {"role": "user", "content": content}])
        > deps.config.step("understand").max_input_tokens
    ):
        content = [tool_result(r["tool_use_id"], SIZE_LIMIT_REACHED) for r in results]
        notes.append("A tool result was not added: the conversation reached its size limit.")
    if state.understand_turns >= deps.config.limits.understand_model_turns - 1:
        content.append({"type": "text", "text": LAST_TURN})
    messages = [*state.understand_messages, {"role": "user", "content": content}]
    route = "turn" if state.understand_turns < deps.config.limits.understand_model_turns else "turn_limit"
    update.update(
        {
            "understand_messages": messages,
            "question_rounds_used": rounds_used,
            "record": record,
            "route": route,
            SUMMARY: f"Ran {len(results)} tool call(s) for the agent" + (f"; {len(notes)} note(s)" if notes else ""),
            DETAIL: {"notes": notes, "tools": [b["name"] for b in tool_uses]},
        }
    )
    return update
