"""Step 5, Write (model calls): turns the record into texts for the store, L1 and L2. It decides nothing.

The three writers run at the same time. Each gets only the fields it needs. The store's text never carries the
assistant line: code adds it on the screen. The handoff writer runs only when escalation is recommended, and
code fills the handoff's four SOP fields itself.
"""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel

from agent_suite.domain.models import HandoffText, L1Note, StoreMessage
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.handoff import build_handoff
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.priority import base_reason
from agent_suite.engine.state import WorkflowState
from agent_suite.engine.views import as_block, effective_asset_check, settled_device_check
from agent_suite.services.llm_gateway import LlmRequest, StepMeter
from agent_suite.services.prompts import load_prompt


def needs_handoff(state: WorkflowState) -> bool:
    decision = state.decision
    return decision is not None and (decision.should_escalate or decision.l1_recommendation == "escalate_to_l2")


def plan_view(state: WorkflowState, audience: str) -> list[dict[str, Any]]:
    plan = state.diagnosis.plan if state.diagnosis else None
    if plan is None:
        return []
    screens = []
    for screen in plan.screens:
        if audience == "store" and screen.actor != "store_staff":
            continue
        screens.append(
            {
                "id": screen.id,
                "actor": screen.actor,
                "title": screen.title,
                "lines": [line.text for line in screen.lines],
                "question": screen.question.text if screen.question else "",
            }
        )
    return screens


def store_view(state: WorkflowState) -> dict[str, Any]:
    form, decision, lookups = state.record.form, state.decision, state.lookups
    assert decision is not None
    ask = state.diagnosis.ask[0].text if state.diagnosis and state.diagnosis.ask else ""
    return {
        "store_name": lookups.store.store_name if lookups and lookups.store else "",
        "problem_in_store_words": form.problem_in_store_words if form else "",
        "device": lookups.device.asset_id if lookups and lookups.device else "",
        "what_happens_next": decision.final_move,
        "l1_recommendation": decision.l1_recommendation,
        "urgent": decision.urgent,
        "store_screens_in_the_plan": plan_view(state, "store")
        if decision.final_move in {"guide", "approved_fix"}
        else [],
        "fix_offered": decision.automation_allowed,
        "question_for_the_store": ask if decision.final_move == "ask" else "",
        "abusive_language": bool(form and form.abusive_language),
        "run_mode": state.mode.value,
    }


def l1_view(state: WorkflowState) -> dict[str, Any]:
    form, decision, lookups, diagnosis = state.record.form, state.decision, state.lookups, state.diagnosis
    assert decision is not None
    return {
        "ticket": {
            "ticket_id": state.ticket_id,
            "subject": state.ticket.subject if state.ticket else "",
            "category": state.ticket.category if state.ticket else "",
        },
        "record": {
            "form": form.model_dump() if form else None,
            "complete": state.record.complete,
            "completed_how": state.record.completed_how,
            "missing_facts": state.record.missing_facts,
            "question_rounds": [{"mode": r.mode, "answers": r.answers} for r in state.record.rounds],
        },
        "lookups": {
            "asset_check": check.model_dump() if lookups and (check := effective_asset_check(lookups)) else None,
            "device": lookups.device.model_dump() if lookups and lookups.device else None,
            **settled_device_check(lookups),
            "priority": lookups.priority if lookups else "",
            "priority_base_from": base_reason(lookups.base_priority_source, lookups.impact_quote) if lookups else "",
            "priority_overrides": lookups.priority_overrides if lookups else [],
            "sla": lookups.sla.model_dump() if lookups and lookups.sla else None,
            "earlier_tickets": [t.ticket_id for t in lookups.related_tickets] if lookups else [],
            "known_issues": [k.model_dump() for k in lookups.known_issues] if lookups else [],
            "systems_with_no_record": lookups.unknown_systems if lookups else [],
        },
        "diagnosis": None
        if diagnosis is None
        else {
            "likely_cause": diagnosis.likely_cause,
            "primary_runbook": diagnosis.primary_runbook,
            "steps_already_tried": diagnosis.steps_already_tried,
            "missing_facts": diagnosis.missing_facts,
            "should_escalate": diagnosis.should_escalate,
        },
        "decision": decision.model_dump(),
        "plan": plan_view(state, "l1"),
        "plan_validator": state.plan_check.model_dump() if state.plan_check else None,
    }


def handoff_view(state: WorkflowState) -> dict[str, Any]:
    diagnosis, lookups = state.diagnosis, state.lookups
    handoff = build_handoff(state.record, lookups)
    return {
        "four_fields_filled_by_code": handoff.model_dump(
            include={"asset_id", "error_text", "steps_tried", "store_impact"}
        ),
        "missing_fields": handoff.missing_fields,
        "device": lookups.device.model_dump() if lookups and lookups.device else None,
        "known_issues": [k.model_dump() for k in lookups.known_issues] if lookups else [],
        "likely_cause": diagnosis.likely_cause if diagnosis else "",
        "evidence": [e.model_dump() for e in diagnosis.evidence] if diagnosis else [],
        "primary_runbook": diagnosis.primary_runbook if diagnosis else "",
        "urgent": state.decision.urgent if state.decision else False,
        "decision": state.decision.model_dump(include={"final_move", "l1_recommendation", "reasons", "should_escalate"})
        if state.decision
        else None,
    }


def feedback_block(state: WorkflowState) -> list[dict[str, Any]]:
    if not state.drafts.check_issues or state.drafts.check_state == "passed":
        return []
    issues = [i.model_dump() for i in state.drafts.check_issues]
    note = (
        "Your last draft was sent back with these problems. Fix them in the new text. Do not mention this "
        "review or its findings in the text itself: the reader never sees it."
    )
    return [{"type": "text", "text": f"{note}\n{as_block('sent_back_by_check', issues)}"}]


async def run_writer(
    deps: RunDeps, state: WorkflowState, meter: StepMeter, step: str, view: dict[str, Any], model: type[BaseModel]
) -> BaseModel:
    settings = deps.config.step(step)
    request = LlmRequest(
        step=step,
        call_no=state.write_passes + 1,
        prompt=load_prompt(step, settings.prompt_version),
        messages=[
            {"role": "user", "content": [{"type": "text", "text": as_block("case", view)}, *feedback_block(state)]}
        ],
        output_model=model,
    )
    response = await deps.gateway.call(request, deps.budget(state.run_id, step, meter))
    assert response.parsed is not None
    return response.parsed


@step_node("write")
async def write(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    jobs: dict[str, asyncio.Task[BaseModel]] = {}
    try:
        async with asyncio.TaskGroup() as group:
            jobs["store"] = group.create_task(
                run_writer(deps, state, meter, "write_store", store_view(state), StoreMessage)
            )
            jobs["l1"] = group.create_task(run_writer(deps, state, meter, "write_l1", l1_view(state), L1Note))
            if needs_handoff(state):
                jobs["handoff"] = group.create_task(
                    run_writer(deps, state, meter, "write_handoff", handoff_view(state), HandoffText)
                )
    except ExceptionGroup as group_error:
        raise group_error.exceptions[0] from None

    store = jobs["store"].result()
    l1 = jobs["l1"].result()
    handoff_text = jobs["handoff"].result() if "handoff" in jobs else None
    assert isinstance(store, StoreMessage) and isinstance(l1, L1Note)
    assert handoff_text is None or isinstance(handoff_text, HandoffText)
    drafts = state.drafts.model_copy(
        update={"store_message": store, "l1_note": l1, "handoff_text": handoff_text, "check_state": "pending"}
    )
    handoff = build_handoff(state.record, state.lookups, handoff_text) if handoff_text else None
    return {
        "drafts": drafts,
        "handoff": handoff,
        "write_passes": state.write_passes + 1,
        "route": "check",
        SUMMARY: "Drafted the store's reply and the L1 note" + (" and the L2 handoff" if handoff_text else ""),
        DETAIL: {
            "store_message": store.text,
            "l1_note": l1.model_dump(),
            "handoff": handoff_text and handoff_text.model_dump(),
        },
    }
