"""The question screen: the one place where Understand's question rounds (and Diagnose's move ask) wait.

This node only reads state before interrupt(), as LangGraph requires: on resume it runs again from its first
line, so no model call, write or action comes before the pause. The answer is processed after it.
A typed answer goes back to the Understand agent as text; no extra model call is needed here.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from langgraph.runtime import Runtime
from langgraph.types import interrupt
from sqlalchemy import update

from agent_suite.db.models import QuestionRoundRow
from agent_suite.domain.models import Outcome, RoundQuestion
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.priority import IMPACT_PRIORITY, STORE_ANSWER
from agent_suite.engine.screens import Answer, ScreenPayload, answer_as_text, question_screen
from agent_suite.engine.state import WorkflowState


def build_screen(state: WorkflowState, deps: RunDeps) -> ScreenPayload:
    pending = state.pending_ask
    assert pending is not None
    expires = deps.clock.now() + timedelta(minutes=deps.config.limits.question_screen_minutes)
    return question_screen(
        screen_id=f"{state.run_id}-S{state.screen_seq + 1}",
        run_id=state.run_id,
        ticket_id=state.ticket_id,
        questions=pending.questions,
        expires_at=expires.isoformat(),
        round_no=pending.round_no,
    )


def with_sources(rows: list[dict[str, Any]], questions: list[RoundQuestion]) -> list[dict[str, Any]]:
    """A choice that came from data, such as a light from a printer's spec sheet, keeps its source in the answer,
    so Diagnose and the writers read what that light means in the spec sheet, not only its colour."""
    by_text = {q.text: q for q in questions}
    for row in rows:
        question = by_text.get(row.get("question", ""))
        choice = next((c for c in question.choices if c.id == row.get("choice_id")), None) if question else None
        if choice is not None and choice.source is not None:
            row["source"] = {
                "doc_id": choice.source.doc_id,
                "heading": choice.source.heading_path,
                "row": choice.source.quote,
            }
    return rows


async def ask(state: WorkflowState, *, runtime: Runtime[RunDeps]) -> dict[str, Any]:
    deps = runtime.context
    screen = build_screen(state, deps)
    raw = interrupt(screen.model_dump(mode="json"), response_schema=Answer)
    answer = raw if isinstance(raw, Answer) else Answer.model_validate(raw)
    return await process_answer(state, deps, screen, answer)


async def process_answer(state: WorkflowState, deps: RunDeps, screen: ScreenPayload, answer: Answer) -> dict[str, Any]:
    pending = state.pending_ask
    assert pending is not None
    rows = with_sources(answer_as_text(screen, answer), pending.questions) if answer.action == "submit" else []
    async with deps.sessionmaker() as session:
        await session.execute(
            update(QuestionRoundRow)
            .where(QuestionRoundRow.run_id == state.run_id, QuestionRoundRow.round_no == pending.round_no)
            .values(answers=[*rows, {"action": answer.action}], answered_at=deps.clock.now())
        )
        await session.commit()

    rounds = list(state.record.rounds)
    if rounds and rounds[-1].round_no == pending.round_no:
        rounds[-1] = rounds[-1].model_copy(update={"answers": rows})
    record = state.record.model_copy(update={"rounds": rounds})
    common: dict[str, Any] = {
        "record": record,
        "pending_ask": None,
        "pending_tool_results": [],
        "screen_seq": state.screen_seq + 1,
        "question_rounds_used": max(state.question_rounds_used, pending.round_no)
        if pending.from_step == "understand"
        else state.question_rounds_used,
        "pass_started_at": deps.clock.now().timestamp(),
    }

    if answer.action == "works_now":
        outcome = Outcome(kind="works_now_on_question", reason="The store manager said it works now.")
        return {**common, "outcome": outcome, "route": "works_now"}
    if answer.action in {"need_person", "expired"}:
        reason = (
            "The store manager asked for an L1 person."
            if answer.action == "need_person"
            else ("The question screen was left unanswered for 15 minutes.")
        )
        return {**common, "outcome": Outcome(kind="question_screen_to_l1", reason=reason), "route": "to_l1"}

    impact = [entry for entry, row in zip(answer.entries, rows, strict=True) if row["fact"] == "impact"]
    lookups = state.lookups
    if impact and impact[0].kind == "choice" and impact[0].choice_id in IMPACT_PRIORITY and lookups is not None:
        lookups = lookups.model_copy(
            update={
                "base_priority": IMPACT_PRIORITY[impact[0].choice_id],
                "base_priority_source": STORE_ANSWER,
                "impact_level": impact[0].choice_id,
                "impact_level_source": STORE_ANSWER,
                "impact_quote": "",
            }
        )
    if pending.from_step == "diagnose":
        return {**common, "lookups": lookups, "route": "diagnose"}

    ask_result = {"type": "tool_result", "tool_use_id": pending.tool_use_id, "content": json.dumps({"answers": rows})}
    messages = [*state.understand_messages, {"role": "user", "content": [*state.pending_tool_results, ask_result]}]
    return {**common, "lookups": lookups, "understand_messages": messages, "route": "turn"}
