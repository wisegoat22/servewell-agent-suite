"""Loop 3, the guided session: one screen at a time from the checked plan.

Code picks each next screen; no agent runs while the session goes to plan. The only model call is the Haiku call
that reads a typed answer. The session stops in five cases: the store manager cannot do the step or a typed
answer fits no option (back to Diagnose, once), the plan reaches a handover, 15 minutes pass, or a person is
asked for (straight to L1). The fix runs only after the store manager's approval, and code reads the device
status again and asks whether the test print came out.

The pause nodes only read state before interrupt(); every write and action happens in a wrapped node after it.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from agent_suite.domain.exceptions import ActionRefusedError
from agent_suite.domain.models import (
    AnswerReading,
    GuidedAnswerRecord,
    GuidedPlan,
    GuidedSessionState,
    NextRef,
    Outcome,
    Screen,
)
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.guardrails.scope import only_till
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.nodes.lookups import tool_context
from agent_suite.engine.screens import Answer, ScreenChoice, ScreenLine, ScreenPayload, ScreenQuestion
from agent_suite.engine.state import WorkflowState
from agent_suite.engine.views import as_block
from agent_suite.services.llm_gateway import LlmRequest, StepMeter
from agent_suite.services.prompts import load_prompt

AUTOMATION = "restart_print_service"
VERIFY_SCREEN = "verify-test-print"
NO_RUNBOOK_TEXT = (
    "We could not find a support guide that fits this problem, so we will not suggest steps. "
    "An L1 support person will take your ticket."
)


# --- building screens (pure: they only read the state) ----------------------------------------------------


def plan_screen(plan: GuidedPlan, screen_id: str) -> Screen | None:
    return next((s for s in plan.screens if s.id == screen_id), None)


def session_expires(state: WorkflowState, deps: RunDeps) -> str:
    started = datetime.fromisoformat(state.guided.started_at)
    return (started + timedelta(minutes=deps.config.limits.guided_session_minutes)).isoformat()


def store_screen_count(plan: GuidedPlan) -> int:
    return sum(1 for s in plan.screens if s.actor == "store_staff")


def guided_screen(state: WorkflowState, deps: RunDeps) -> ScreenPayload:
    guided = state.guided
    assert guided.plan is not None
    common: dict[str, Any] = {
        "screen_id": f"{state.run_id}-S{state.screen_seq + 1}",
        "run_id": state.run_id,
        "ticket_id": state.ticket_id,
        "kind": "steps",
        "step_number": guided.screens_shown + 1,
        "steps_total_estimate": max(store_screen_count(guided.plan), guided.screens_shown + 1),
        "expires_at": session_expires(state, deps),
    }
    if guided.current_screen_id == VERIFY_SCREEN:
        result = state.automation.get("result", {})
        after = result.get("after") or {}
        reading = (
            f"The print service now reads {after.get('print_service_state', 'unknown')} with "
            f"{after.get('queued_jobs', 'unknown')} job(s) queued (simulated)."
        )
        return ScreenPayload(
            **common,
            actor="store_staff",
            title="Did the test print come out?",
            lines=[ScreenLine(text="The print service was restarted on the POS terminal."), ScreenLine(text=reading)],
            questions=[
                ScreenQuestion(
                    id="q1",
                    text="Print a test receipt. Did it come out?",
                    choices=[ScreenChoice(id="printed", label="Yes, it printed"), ScreenChoice(id="not", label="No")],
                )
            ],
            buttons=["submit", "works_now", "need_person", "cannot_do"],
        )
    screen = plan_screen(guided.plan, guided.current_screen_id)
    assert screen is not None
    questions = []
    if screen.question is not None:
        questions = [
            ScreenQuestion(
                id="q1",
                text=screen.question.text,
                choices=[ScreenChoice(id=o.id, label=o.label) for o in screen.question.options],
                source=screen.question.source,
            )
        ]
    return ScreenPayload(
        **common,
        actor=screen.actor,
        title=screen.title,
        lines=[ScreenLine(text=line.text, sources=[line.source]) for line in screen.lines],
        questions=questions,
        buttons=["submit" if questions else "done", "works_now", "need_person", "cannot_do"],
    )


# --- following the plan -----------------------------------------------------------------------------------


def end_session(state: WorkflowState, kind: str, reason: str, status: str) -> dict[str, Any]:
    """works_now ends in the closing pass and then L1's confirmation; handover sends the ticket to L1 at once
    and then runs the closing pass for the L1 note."""
    guided = state.guided.model_copy(update={"status": status, "stop_reason": reason})
    outcome_kind = "works_now_in_session" if kind == "works_now" else "session_handover"
    outcome = Outcome(kind=outcome_kind, reason=reason, closing_pass=True)
    route = "closing" if kind == "works_now" else "handover"
    return {"guided": guided, "closing_kind": kind, "outcome": outcome, "route": route}


def replan_or_handover(state: WorkflowState, deps: RunDeps, reason: str) -> dict[str, Any]:
    """Back to Diagnose with every step and answer so far, for one change of path; after that, to L1."""
    if state.guided.path_changes >= deps.config.limits.path_changes:
        return end_session(state, "handover", f"{reason} No other path is left.", "handover")
    guided = state.guided.model_copy(
        update={"status": "stopped", "stop_reason": reason, "path_changes": state.guided.path_changes + 1}
    )
    history = [
        f"Screen {a.screen_id}: {a.action}"
        + (f" ({a.option_id})" if a.option_id else "")
        + (f": {a.text}" if a.text else "")
        for a in state.guided.answers
    ]
    feedback = [f"Change of path: {reason}", *(f"Guided session so far: {h}" for h in history)]
    return {
        "guided": guided,
        "plan_attempts": 0,
        "diagnose_feedback": feedback,
        "route": "diagnose",
    }


def follow(state: WorkflowState, deps: RunDeps, ref: NextRef, updates: dict[str, Any]) -> dict[str, Any]:
    working = state.model_copy(update=updates)
    plan = working.guided.plan
    assert plan is not None
    if ref.kind == "resolved":
        return {**updates, **end_session(working, "works_now", "The guided steps solved the problem.", "resolved")}
    if ref.kind == "handover":
        return {
            **updates,
            **end_session(working, "handover", ref.reason or "The runbook says to hand over.", "handover"),
        }
    if ref.kind == "replan":
        return {**updates, **replan_or_handover(working, deps, "The plan says this path is used up.")}
    target = plan_screen(plan, ref.screen_id)
    if target is None:
        return {
            **updates,
            **end_session(working, "handover", "The plan points to a screen that does not exist.", "handover"),
        }
    guided = working.guided.model_copy(update={"current_screen_id": target.id})
    if target.actor == "automation":
        return {**updates, "guided": guided, "route": "approval_prep"}
    if target.actor == "l1_person":
        ended = end_session(
            working.model_copy(update={"guided": guided}),
            "handover",
            f"The next step is for an L1 person: {target.title}.",
            "handover",
        )
        return {**updates, **ended}
    if guided.screens_shown >= deps.config.limits.store_screens:
        return {**updates, **end_session(working, "handover", "The store screen limit is reached.", "handover")}
    return {**updates, "guided": guided, "route": "guided"}


def start_session(state: WorkflowState, deps: RunDeps) -> dict[str, Any]:
    """Act opens the session from the checked plan."""
    plan = state.diagnosis.plan if state.diagnosis else None
    assert plan is not None
    guided = GuidedSessionState(
        plan=plan,
        current_screen_id="",
        status="active",
        started_at=deps.clock.now().isoformat(),
        path_changes=state.guided.path_changes,
        automation_attempts=state.guided.automation_attempts,
        answers=state.guided.answers,
    )
    working = state.model_copy(update={"guided": guided})
    return follow(working, deps, NextRef(kind="screen", screen_id=plan.start_screen_id, reason=""), {"guided": guided})


def after_verify(state: WorkflowState, deps: RunDeps, printed: bool, updates: dict[str, Any]) -> dict[str, Any]:
    if printed:
        return {
            **updates,
            **end_session(
                state.model_copy(update=updates), "works_now", "The fix worked: the test print came out.", "resolved"
            ),
        }
    next_ref = NextRef.model_validate(
        state.automation.get("next") or {"kind": "handover", "screen_id": "", "reason": ""}
    )
    if next_ref.kind != "screen":
        next_ref = NextRef(kind="handover", screen_id="", reason="The test print did not come out after the fix.")
    return follow(state, deps, next_ref, updates)


# --- the pause nodes --------------------------------------------------------------------------------------


async def guided(state: WorkflowState, *, runtime: Runtime[RunDeps]) -> dict[str, Any]:
    deps = runtime.context
    screen = guided_screen(state, deps)
    raw = interrupt(screen.model_dump(mode="json"), response_schema=Answer)
    answer = raw if isinstance(raw, Answer) else Answer.model_validate(raw)
    return process_guided_answer(state, deps, screen, answer)


def process_guided_answer(state: WorkflowState, deps: RunDeps, screen: ScreenPayload, answer: Answer) -> dict[str, Any]:
    entry = answer.entries[0] if answer.entries else None
    record = GuidedAnswerRecord(
        screen_id=state.guided.current_screen_id,
        action=answer.action,
        option_id=entry.choice_id if entry and entry.kind == "choice" else "",
        text=entry.text
        if entry and entry.kind == "other"
        else ("I am not sure" if entry and entry.kind == "not_sure" else ""),
        at=deps.clock.now().isoformat(),
    )
    guided = state.guided.model_copy(
        update={
            "answers": [*state.guided.answers, record],
            "screens_shown": state.guided.screens_shown + 1,
            "tried_screen_ids": [*state.guided.tried_screen_ids, state.guided.current_screen_id],
        }
    )
    updates: dict[str, Any] = {"guided": guided, "screen_seq": state.screen_seq + 1}
    working = state.model_copy(update=updates)
    if answer.action == "works_now":
        return {**updates, **end_session(working, "works_now", "The store manager said it works now.", "resolved")}
    if answer.action == "need_person":
        return {**updates, **end_session(working, "handover", "The store manager asked for an L1 person.", "stopped")}
    if answer.action == "expired":
        return {**updates, **end_session(working, "handover", "The guided session passed its 15 minutes.", "stopped")}
    if answer.action == "cannot_do":
        return {**updates, **replan_or_handover(working, deps, f"The store manager could not do '{screen.title}'.")}
    if state.guided.current_screen_id == VERIFY_SCREEN:
        printed = bool(entry and entry.kind == "choice" and entry.choice_id == "printed")
        return after_verify(working, deps, printed, updates)
    plan = state.guided.plan
    assert plan is not None
    current = plan_screen(plan, state.guided.current_screen_id)
    assert current is not None
    if answer.action == "done" or current.question is None:
        return follow(working, deps, current.on_done, updates)
    if entry is not None and entry.kind == "choice":
        option = next(o for o in current.question.options if o.id == entry.choice_id)
        return follow(working, deps, option.next, updates)
    if entry is not None and entry.kind == "other":
        typed = {"screen_id": current.id, "text": entry.text}
        return {**updates, "pending_typed": typed, "route": "interpret"}
    return {**updates, **replan_or_handover(working, deps, f"The store manager was not sure at '{current.title}'.")}


@step_node("guided")
async def interpret(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    """Something else: one Haiku call maps the typed text to one of the screen's options, or to none."""
    plan = state.guided.plan
    assert plan is not None
    screen = plan_screen(plan, str(state.pending_typed.get("screen_id", "")))
    assert screen is not None and screen.question is not None
    view = {
        "question": screen.question.text,
        "options": [{"id": o.id, "label": o.label} for o in screen.question.options],
        "typed_answer": str(state.pending_typed.get("text", ""))[: deps.config.limits.free_text_answer_chars],
    }
    settings = deps.config.step("interpret_answer")
    request = LlmRequest(
        step="interpret_answer",
        call_no=len(state.guided.answers),
        prompt=load_prompt("interpret_answer", settings.prompt_version),
        messages=[{"role": "user", "content": [{"type": "text", "text": as_block("answer", view)}]}],
        output_model=AnswerReading,
    )
    response = await deps.gateway.call(request, deps.budget(state.run_id, "interpret_answer", meter))
    reading = response.parsed
    assert isinstance(reading, AnswerReading)
    option = next((o for o in screen.question.options if reading.fits and o.id == reading.option_id), None)
    updates: dict[str, Any] = {"pending_typed": {}, DETAIL: {"reading": reading.model_dump(), "view": view}}
    if option is None:
        result = replan_or_handover(state, deps, f"The typed answer fits no option at '{screen.title}'.")
        return {**updates, **result, SUMMARY: "The typed answer fits no option"}
    return {**updates, **follow(state, deps, option.next, {}), SUMMARY: f"The typed answer fits option {option.id}"}


async def no_runbook(state: WorkflowState, *, runtime: Runtime[RunDeps]) -> dict[str, Any]:
    """One plain screen that says no guide fits, with one button to send the ticket to L1."""
    screen = ScreenPayload(
        screen_id=f"{state.run_id}-S{state.screen_seq + 1}",
        run_id=state.run_id,
        ticket_id=state.ticket_id,
        kind="no_runbook",
        title="We could not find a guide for this problem",
        lines=[ScreenLine(text=NO_RUNBOOK_TEXT)],
        buttons=["send_to_l1", "need_person"],
    )
    interrupt(screen.model_dump(mode="json"), response_schema=Answer)
    return {"screen_seq": state.screen_seq + 1, "route": "handover"}


# --- the approved fix -------------------------------------------------------------------------------------


def pos_terminal(state: WorkflowState) -> str:
    return only_till(state.lookups.store_assets) if state.lookups else ""


@step_node("approval")
async def approval_prep(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    """Check the conditions of the policy again right before asking, then ask for the approval."""
    plan = state.guided.plan
    assert plan is not None and state.lookups is not None and state.decision is not None
    screen = plan_screen(plan, state.guided.current_screen_id)
    assert screen is not None
    tools = deps.tools(tool_context(state))
    printer = state.lookups.device
    terminal = pos_terminal(state)
    policy = await tools.call(
        "act", "get_automation_policy", {"automation": AUTOMATION, "asset_type": "Receipt Printer"}
    )
    status = (
        await tools.call("act", "get_device_status", {"asset_id": printer.asset_id}) if printer is not None else None
    )
    stuck = (
        status is not None
        and status.available
        and (status.print_service_state in {"stopped", "stuck", "error"} or bool(status.queued_jobs))
    )
    missing = [
        name
        for name, ok in {
            "an active policy": policy is not None and policy.status == "active",
            "a device status that shows the print service stopped or jobs stuck": stuck,
            "a valid printer and exactly one till in the store": printer is not None and bool(terminal),
            "no earlier automation on this ticket": state.guided.automation_attempts
            < deps.config.limits.automation_attempts,
            "the fix allowed by Decide": state.decision.automation_allowed,
        }.items()
        if not ok
    ]
    if missing:
        reason = "The fix could not be offered (missing: " + ", ".join(missing) + "). An L1 person takes this step."
        return {**end_session(state, "handover", reason, "handover"), SUMMARY: "The fix is not offered; L1 takes it"}
    assert printer is not None and status is not None and policy is not None
    expires = deps.clock.now() + timedelta(minutes=deps.config.limits.approval_minutes)
    reading = f"The print service is {status.print_service_state} with {status.queued_jobs} job(s) queued (simulated)."
    card = {
        "automation": AUTOMATION,
        "what_happens": "Restart the Windows print service on the POS terminal and clear its print queue.",
        "target_asset_id": terminal,
        "printer_asset_id": printer.asset_id,
        "why": reading,
        "interrupts": "Printing from this terminal stops for about a minute. Queued jobs are cleared.",
        "policy_ref": policy.policy_id,
        "policy_sample": policy.sample,
        "expires_at": expires.isoformat(),
    }
    approval = await deps.platform.request_approval(
        run_id=state.run_id,
        ticket_id=state.ticket_id,
        kind="automation",
        requested_from="store_manager",
        policy_ref=policy.policy_id,
        reason=reading,
        payload=card,
        expires_at=expires,
        key=f"{state.run_id}:approval:{state.guided.automation_attempts + 1}",
    )
    await tools.record_external("act", "request_approval", {"automation": AUTOMATION}, str(approval))
    automation = {**card, "approval_id": approval["approval_id"], "next": screen.on_done.model_dump()}
    return {
        "automation": automation,
        "route": "approval",
        SUMMARY: f"Asked the store manager to approve the fix on {terminal}",
    }


async def approval(state: WorkflowState, *, runtime: Runtime[RunDeps]) -> dict[str, Any]:
    deps = runtime.context
    card = state.automation
    screen = ScreenPayload(
        screen_id=f"{state.run_id}-S{state.screen_seq + 1}",
        run_id=state.run_id,
        ticket_id=state.ticket_id,
        kind="approval",
        actor="automation",
        step_number=state.guided.screens_shown + 1,
        title="Approve a fix?",
        lines=[ScreenLine(text=str(card.get("what_happens", ""))), ScreenLine(text=str(card.get("why", "")))],
        buttons=["approve", "decline", "works_now", "need_person"],
        expires_at=str(card.get("expires_at")),
        approval=card,
    )
    raw = interrupt(screen.model_dump(mode="json"), response_schema=Answer)
    answer = raw if isinstance(raw, Answer) else Answer.model_validate(raw)
    decided = {"approve": "approved", "decline": "declined", "expired": "expired"}.get(answer.action, "declined")
    await deps.platform.decide_approval(str(card["approval_id"]), decided, "Store Manager")
    updates: dict[str, Any] = {
        "screen_seq": state.screen_seq + 1,
        "automation": {**card, "decision": decided},
    }
    working = state.model_copy(update=updates)
    if answer.action == "approve":
        return {**updates, "route": "automation"}
    if answer.action == "works_now":
        return {**updates, **end_session(working, "works_now", "The store manager said it works now.", "resolved")}
    reason = {
        "decline": "The store manager declined the fix; the remaining L1 steps go to L1.",
        "expired": "The approval was not given within 10 minutes.",
    }.get(answer.action, "The store manager asked for an L1 person.")
    return {**updates, **end_session(working, "handover", reason, "stopped")}


@step_node("automation")
async def automation(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    """Run the approved fix once, read the status again, and ask whether the test print came out."""
    card = state.automation
    tools = deps.tools(tool_context(state))
    policy = await tools.call(
        "act", "get_automation_policy", {"automation": AUTOMATION, "asset_type": "Receipt Printer"}
    )
    if policy is None or policy.status != "active":
        return end_session(state, "handover", "The automation policy was suspended; L1 takes this step.", "handover")
    attempts = state.guided.automation_attempts + 1
    try:
        result = await deps.platform.run_automation(
            automation=AUTOMATION,
            target_asset_id=str(card["target_asset_id"]),
            printer_asset_id=str(card["printer_asset_id"]),
            approval_id=str(card["approval_id"]),
            run_id=state.run_id,
            ticket_id=state.ticket_id,
            key=f"{state.run_id}:automation:{attempts}",
        )
    except ActionRefusedError as exc:
        return end_session(state, "handover", f"The fix could not run: {exc}", "handover")
    await tools.record_external("act", "run_automation", {"automation": AUTOMATION}, str(result.get("status")))
    after = await tools.call("act", "get_device_status", {"asset_id": str(card["printer_asset_id"])})
    guided = state.guided.model_copy(update={"automation_attempts": attempts, "current_screen_id": VERIFY_SCREEN})
    automation_state = {**card, "result": {**result, "after": after.model_dump() if after else result.get("after")}}
    return {
        "guided": guided,
        "automation": automation_state,
        "route": "guided",
        SUMMARY: f"Ran the approved fix (simulated): {result.get('status')}",
        DETAIL: {"result": result},
    }
