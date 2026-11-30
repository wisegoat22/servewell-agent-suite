"""The failure path.

Nothing is lost and nothing fails silently. The ticket goes to L1 at once in the assistant unavailable group,
with what the code steps found without the model: the lookups and the top runbooks from a local search. If
Check could not run, the drafts are marked as not checked and nothing reaches the store. The store manager
sees one plain screen with send to L1 and try again; L1 sees the ticket at the same time and can finish it by
hand. Try again continues from the step that failed, using the saved checkpoint.
"""

from __future__ import annotations

import logging
from typing import Any

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from agent_suite.domain.models import SearchResult
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.handoff import build_handoff
from agent_suite.engine.nodes.l1 import l1_answer, l1_screen
from agent_suite.engine.nodes.lookups import tool_context
from agent_suite.engine.screens import Answer, ScreenLine, ScreenPayload
from agent_suite.engine.state import WorkflowState
from agent_suite.services.platform.markdown import normalise

log = logging.getLogger(__name__)

UNAVAILABLE_TITLE = "The assistant is not working right now"
UNAVAILABLE_TEXT = "Your ticket is saved and L1 support can see it. You can send it to L1 now or try again."
SENT_TITLE = "Your ticket is with L1 support"
SENT_TEXT = "An L1 support person has your ticket. You can try the assistant again until they pick it up."


def last_kind(state: WorkflowState) -> str:
    return state.errors[-1].error_class if state.errors else "failed"


async def top_runbooks(state: WorkflowState, deps: RunDeps) -> list[dict[str, Any]]:
    if state.ticket is None:
        return []
    query = normalise(f"{state.ticket.subject} {state.ticket.description}")[:1000]
    result: SearchResult = await deps.tools(tool_context(state)).call(
        "failure", "search_knowledge", {"query": query, "doc_types": ["runbook"]}
    )
    return [{"doc_id": h.doc_id, "title": h.title, "passes_bar": result.passes_bar} for h in result.hits[:3]]


async def failure(state: WorkflowState, *, runtime: Runtime[RunDeps]) -> dict[str, Any]:
    """Not wrapped: it must not route to itself. It builds L1's package without the model and hands over."""
    deps = runtime.context
    seq = await deps.recorder.start(state.run_id, "failure")
    kind = last_kind(state)
    drafts = state.drafts
    if state.failed_step in {"check", "closing_check"}:
        drafts = drafts.model_copy(update={"check_state": "not_checked"})
    runbooks: list[dict[str, Any]] = []
    try:
        runbooks = await top_runbooks(state, deps)
        handoff = state.handoff or build_handoff(state.record, state.lookups)
        package = {
            "ticket_status": "with_l1",
            "handoff": handoff.model_dump(),
            "check_state": drafts.check_state,
            "reason": "The assistant is not available. Carry on with the ticket yourself.",
            "recommendation": "needs_l1_person",
            "assistant_unavailable": True,
            "failed_step": state.failed_step,
            "top_runbooks": runbooks,
            "priority": state.lookups.priority if state.lookups else "",
        }
        await deps.platform.hand_to_l1(
            state.ticket_id, state.run_id, package, key=f"{state.run_id}:failure:{len(state.errors)}"
        )
    except Exception:  # the failure path itself must reach the people; the details are in the log
        log.exception("Building the L1 package failed for run %s", state.run_id)
    await deps.recorder.finish(
        state.run_id,
        seq,
        status="done",
        summary=f"The assistant is unavailable ({kind}); the ticket is with L1",
        detail={"failed_step": state.failed_step, "top_runbooks": runbooks},
    )
    return {"drafts": drafts, "handed_over": True, "ticket_stage": "with_l1", "route": "failure_wait"}


async def failure_wait(state: WorkflowState, *, runtime: Runtime[RunDeps]) -> dict[str, Any]:
    kind = last_kind(state)
    sent = kind == "sent_to_l1"
    run_status = "failed" if kind == "failed" else "assistant_unavailable"
    companion = l1_screen(state).model_copy(update={"screen_id": f"{state.run_id}-L{state.screen_seq + 1}"})
    screen = ScreenPayload(
        screen_id=f"{state.run_id}-S{state.screen_seq + 1}",
        run_id=state.run_id,
        ticket_id=state.ticket_id,
        kind="unavailable",
        title=SENT_TITLE if sent else UNAVAILABLE_TITLE,
        lines=[ScreenLine(text=SENT_TEXT if sent else UNAVAILABLE_TEXT)],
        buttons=["send_to_l1", "try_again"],
        extra={"run_status": run_status, "companion": companion.model_dump(mode="json")},
    )
    raw = interrupt(screen.model_dump(mode="json"), response_schema=Answer)
    answer = raw if isinstance(raw, Answer) else Answer.model_validate(raw)
    if answer.action == "try_again":
        return {
            "route": state.failed_node or "receive",
            "screen_seq": state.screen_seq + 1,
            "handed_over": False,
            "ticket_stage": "",
            "failed_step": "",
        }
    if answer.action == "send_to_l1":
        return {"route": "l1_wait", "screen_seq": state.screen_seq + 1}
    return l1_answer(state, answer)
