"""The handover to L1 and the closing pass.

L1 owns every ticket. A handover puts the ticket in L1's queue at once with the record that code builds; the
store sees a fixed message unless Check passed a model text for it. When a guided session ends, the closing
pass writes the store's closing summary (it works now) or the updated L1 note (a handover), Check tests them,
and a rejected closing text is rewritten once. After a second rejection L1 gets it marked as rejected.
"""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel

from agent_suite.domain.models import CheckResult, Drafts, HandoffText, L1Note, StoreMessage
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.guardrails.grounding import check_handoff, check_texts
from agent_suite.engine.handoff import build_handoff
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.nodes.check import draft_texts, judge_message, known_assets, sources
from agent_suite.engine.nodes.decide import fetch_documents
from agent_suite.engine.nodes.lookups import tool_context
from agent_suite.engine.nodes.write import handoff_view, l1_view, run_writer, store_view
from agent_suite.engine.state import WorkflowState
from agent_suite.engine.views import session_view
from agent_suite.services.llm_gateway import LlmRequest, StepMeter
from agent_suite.services.prompts import load_prompt

HANDED_OVER_TEXT = "An L1 support person has your ticket now. You do not need to do anything more for the moment."
WORKS_NOW_TEXT = "Good to hear it works now. L1 support will confirm and close the ticket."
WORKS_NOW_KINDS = {"works_now_in_session", "works_now_on_question"}


def ticket_status(state: WorkflowState) -> str:
    outcome = state.outcome.kind if state.outcome else ""
    return "waiting_closure" if outcome in WORKS_NOW_KINDS else "with_l1"


def store_text(state: WorkflowState) -> str:
    """A model text reaches the store only after Check passed it; otherwise a fixed message."""
    if ticket_status(state) == "waiting_closure":
        closing = state.closing_drafts
        if closing.check_state == "passed" and closing.store_message is not None:
            return closing.store_message.text
        return WORKS_NOW_TEXT
    first_pass = state.drafts
    decision = state.decision
    if (
        not state.closing_kind
        and decision is not None
        and decision.final_move == "hand_to_l1"
        and first_pass.check_state in ("passed", "store_passed")
        and first_pass.store_message is not None
    ):
        return first_pass.store_message.text
    return HANDED_OVER_TEXT


def package(state: WorkflowState, status: str) -> dict[str, Any]:
    decision, outcome = state.decision, state.outcome
    closing = state.closing_drafts if state.closing_done else None
    handoff = state.handoff or build_handoff(state.record, state.lookups)
    if closing is not None and closing.handoff_text is not None:
        handoff = build_handoff(state.record, state.lookups, closing.handoff_text)
    reason = outcome.reason if outcome and outcome.reason else "; ".join(decision.reasons[:2]) if decision else ""
    return {
        "ticket_status": status,
        "handoff": handoff.model_dump(),
        "check_state": (closing or state.drafts).check_state,
        "reason": reason or "Handed to L1.",
        "recommendation": decision.l1_recommendation if decision else "needs_l1_person",
        "priority": state.lookups.priority if state.lookups else "",
        "draft_only": bool(decision and decision.draft_only),
        "urgent": bool(decision and decision.urgent),
    }


@step_node("handover")
async def handover(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    tools = deps.tools(tool_context(state))
    if state.handed_over:  # back from the closing pass: attach the checked L1 note and any new handoff
        result = await deps.platform.hand_to_l1(
            state.ticket_id, state.run_id, package(state, ticket_status(state)), key=f"{state.run_id}:handover:closing"
        )
        await tools.record_external("act", "hand_to_l1", {"stage": "closing"}, str(result))
        return {"route": "l1_wait", SUMMARY: "Attached the closing L1 note to the ticket"}

    status = ticket_status(state)
    result = await deps.platform.hand_to_l1(
        state.ticket_id, state.run_id, package(state, status), key=f"{state.run_id}:handover:{state.screen_seq}"
    )
    await tools.record_external("act", "hand_to_l1", {"ticket_status": status}, str(result))
    text = store_text(state)
    await deps.platform.post_comment(
        state.ticket_id, "AI Assistant", text, key=f"{state.run_id}:store:{state.screen_seq}"
    )
    await tools.record_external("act", "post_comment", {"to": "store"}, text[:120])
    needs_closing = state.closing_kind == "handover" and not state.closing_done
    return {
        "handed_over": True,
        "ticket_stage": status,
        "route": "closing" if needs_closing else "l1_wait",
        SUMMARY: f"The ticket is with L1 ({status.replace('_', ' ')})",
        DETAIL: {"store_message": text, "package": package(state, status)},
    }


def closing_views(state: WorkflowState) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    session = session_view(state.guided, state.automation)
    store = {**store_view(state), "what_happens_next": f"closing_{state.closing_kind}", "guided_session": session}
    l1 = {**l1_view(state), "closing": True, "guided_session": session}
    escalate = state.diagnosis is not None and state.diagnosis.should_escalate
    handoff = {**handoff_view(state), "guided_session": session} if escalate else None
    return store, l1, handoff


@step_node("closing_write")
async def closing_write(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    working = state.model_copy(update={"drafts": state.closing_drafts})
    store, l1, handoff = closing_views(state)
    jobs: dict[str, asyncio.Task[BaseModel]] = {}
    try:
        async with asyncio.TaskGroup() as group:
            if state.closing_kind == "works_now":
                jobs["store"] = group.create_task(run_writer(deps, working, meter, "write_store", store, StoreMessage))
            jobs["l1"] = group.create_task(run_writer(deps, working, meter, "write_l1", l1, L1Note))
            if handoff is not None:
                jobs["handoff"] = group.create_task(
                    run_writer(deps, working, meter, "write_handoff", handoff, HandoffText)
                )
    except ExceptionGroup as group_error:
        raise group_error.exceptions[0] from None
    store_message = jobs["store"].result() if "store" in jobs else None
    l1_note = jobs["l1"].result()
    handoff_text = jobs["handoff"].result() if "handoff" in jobs else None
    assert isinstance(l1_note, L1Note)
    drafts = Drafts(
        store_message=store_message if isinstance(store_message, StoreMessage) else None,
        l1_note=l1_note,
        handoff_text=handoff_text if isinstance(handoff_text, HandoffText) else None,
        check_state="pending",
        check_issues=state.closing_drafts.check_issues,
    )
    return {
        "closing_drafts": drafts,
        "write_passes": state.write_passes + 1,
        "route": "closing_check",
        SUMMARY: "Wrote the closing texts" + (" for the store and L1" if store_message else " for L1"),
    }


@step_node("closing_check")
async def closing_check(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    working = state.model_copy(update={"drafts": state.closing_drafts})
    if state.closing_drafts.handoff_text is not None:
        working = working.model_copy(
            update={"handoff": build_handoff(state.record, state.lookups, state.closing_drafts.handoff_text)}
        )
    diagnosis = state.diagnosis
    doc_ids = [diagnosis.primary_runbook, *diagnosis.supporting_docs] if diagnosis else []
    docs = await fetch_documents(deps.tools(tool_context(state)), doc_ids)
    wanted = diagnosis.primary_runbook if diagnosis else ""
    runbook = next((d for d in docs.values() if wanted and d.doc_id.endswith(wanted)), None)
    code_issues = [
        *check_texts(draft_texts(working), sources=sources(working, docs), known_assets=known_assets(working)),
        *check_handoff(working.handoff if state.closing_drafts.handoff_text else None),
    ]
    attempt = state.check_attempts + 1
    if any(i.severity == "blocker" for i in code_issues):
        result = CheckResult(passed=False, issues=code_issues, steps_checked=0, steps_grounded=0)
    else:
        settings = deps.config.step("check")
        request = LlmRequest(
            step="check",
            call_no=attempt,
            prompt=load_prompt("check", settings.prompt_version),
            messages=[judge_message(working, runbook, code_issues)],
            output_model=CheckResult,
        )
        response = await deps.gateway.call(request, deps.budget(state.run_id, "check", meter))
        assert isinstance(response.parsed, CheckResult)
        verdict = response.parsed
        passed = verdict.passed and not any(i.severity == "blocker" for i in verdict.issues)
        result = verdict.model_copy(update={"passed": passed, "issues": [*code_issues, *verdict.issues]})
    update: dict[str, Any] = {"check_attempts": attempt, DETAIL: {"issues": [i.model_dump() for i in result.issues]}}
    if result.passed:
        drafts = state.closing_drafts.model_copy(update={"check_state": "passed", "check_issues": result.issues})
        return {
            **update,
            "closing_drafts": drafts,
            "closing_done": True,
            "route": "handover",
            SUMMARY: "Check passed the closing texts",
        }
    if state.closing_attempts == 0:
        drafts = state.closing_drafts.model_copy(update={"check_issues": result.issues})
        return {
            **update,
            "closing_drafts": drafts,
            "closing_attempts": 1,
            "route": "closing",
            SUMMARY: "Check rejected the closing texts; rewriting once",
        }
    drafts = state.closing_drafts.model_copy(update={"check_state": "rejected", "check_issues": result.issues})
    return {
        **update,
        "closing_drafts": drafts,
        "closing_done": True,
        "closing_attempts": 2,
        "route": "handover",
        SUMMARY: "Check rejected the closing texts again; L1 gets them marked as rejected",
    }
