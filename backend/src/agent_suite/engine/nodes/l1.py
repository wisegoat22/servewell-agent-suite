"""The waits for L1 and L2 and their actions. Every L1 action works without the model.

L1 confirms the closure, reopens, works the checklist and resolves, escalates to L2 with the handoff, or routes
the ticket out. L2 reports back, and the ticket returns to L1 for the closure confirmation. Each action carries
the id of the wait it answers; the runner refuses an action for a wait that is no longer current.
"""

from __future__ import annotations

from typing import Any

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from agent_suite.engine.deps import RunDeps
from agent_suite.engine.handoff import build_handoff
from agent_suite.engine.nodes.base import SUMMARY, step_node
from agent_suite.engine.screens import Answer, ScreenLine, ScreenPayload
from agent_suite.engine.state import WorkflowState
from agent_suite.services.llm_gateway import StepMeter

L1_BUTTONS = {
    "waiting_closure": ["confirm_closure", "reopen", "escalate", "route_out"],
    "with_l1": ["resolve", "escalate", "route_out"],
}


def l1_screen(state: WorkflowState) -> ScreenPayload:
    stage = state.ticket_stage or "with_l1"
    title = "Confirm the closure" if stage == "waiting_closure" else "The ticket is with L1"
    reason = state.outcome.reason if state.outcome else ""
    return ScreenPayload(
        screen_id=f"{state.run_id}-L{state.screen_seq + 1}",
        run_id=state.run_id,
        ticket_id=state.ticket_id,
        audience="l1",
        kind="l1_wait",
        actor="l1_person",
        title=title,
        lines=[ScreenLine(text=reason)] if reason else [],
        buttons=L1_BUTTONS.get(stage, L1_BUTTONS["with_l1"]),
        extra={"ticket_stage": stage},
    )


def l1_answer(state: WorkflowState, answer: Answer) -> dict[str, Any]:
    pending = {"action": answer.action, "note": answer.note, "actor": answer.actor or "L1 Agent", "data": answer.data}
    return {"l1_pending": pending, "screen_seq": state.screen_seq + 1, "route": "l1_act"}


async def l1_wait(state: WorkflowState, *, runtime: Runtime[RunDeps]) -> dict[str, Any]:
    raw = interrupt(l1_screen(state).model_dump(mode="json"), response_schema=Answer)
    answer = raw if isinstance(raw, Answer) else Answer.model_validate(raw)
    return l1_answer(state, answer)


async def l2_wait(state: WorkflowState, *, runtime: Runtime[RunDeps]) -> dict[str, Any]:
    handoff = state.handoff or build_handoff(state.record, state.lookups)
    screen = ScreenPayload(
        screen_id=f"{state.run_id}-L{state.screen_seq + 1}",
        run_id=state.run_id,
        ticket_id=state.ticket_id,
        audience="l2",
        kind="l2_wait",
        actor="l2_engineer",
        title="Escalated: report back when done",
        lines=[ScreenLine(text=handoff.summary or "See the handoff.")],
        buttons=["l2_report"],
        extra={"outcomes": ["fixed", "visit_arranged"]},
    )
    raw = interrupt(screen.model_dump(mode="json"), response_schema=Answer)
    answer = raw if isinstance(raw, Answer) else Answer.model_validate(raw)
    return l1_answer(state, answer)


@step_node("l1")
async def l1_act(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    pending = state.l1_pending
    action = str(pending.get("action", ""))
    note = str(pending.get("note", ""))
    platform = deps.platform
    if action == "confirm_closure":
        await platform.confirm_closure(state.ticket_id, note)
        return {"ticket_stage": "closed", "route": "close", SUMMARY: "L1 confirmed the closure"}
    if action == "resolve":
        await platform.resolve(state.ticket_id, note)
        return {"ticket_stage": "closed", "route": "close", SUMMARY: "L1 resolved the ticket"}
    if action == "route_out":
        await platform.route_out(state.ticket_id, note)
        return {"ticket_stage": "routed_out", "route": "close", SUMMARY: "L1 routed the ticket out"}
    if action == "reopen":
        await platform.reopen(state.ticket_id, note)
        return {"ticket_stage": "with_l1", "route": "l1_wait", SUMMARY: "L1 reopened the ticket"}
    if action == "escalate":
        # The handover saved a handoff and L1 may have changed it in the escalation form, so it is never written over.
        if not await platform.has_handoff(state.ticket_id):
            await platform.save_l1_handoff(state.ticket_id, state.run_id, build_handoff(state.record, state.lookups))
        await platform.escalate_to_l2(state.ticket_id, note)
        return {"ticket_stage": "escalated", "route": "l2_wait", SUMMARY: "L1 escalated the ticket to L2"}
    if action == "l2_report":
        outcome = str(pending.get("data", {}).get("outcome", "fixed"))
        await platform.report_back(state.ticket_id, outcome, note)
        return {"ticket_stage": "waiting_closure", "route": "l1_wait", SUMMARY: f"L2 reported back: {outcome}"}
    if action == "send_to_l1":
        return {"route": "l1_wait", SUMMARY: "The ticket stays with L1"}
    raise ValueError(f"Unknown L1 action {action}.")


@step_node("close")
async def close(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    outcome = state.outcome.model_copy(update={"ticket_status": state.ticket_stage}) if state.outcome else None
    return {"outcome": outcome, "route": "end", SUMMARY: f"The run ended: ticket {state.ticket_stage}"}
