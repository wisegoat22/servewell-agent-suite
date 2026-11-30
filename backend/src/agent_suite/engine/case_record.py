"""The full case record of a run, as L1, the reviewer and the scorecard read it.

Every simulated reading carries a simulated mark, and every model text carries its check state, so a reader
can see at a glance what was checked and what was not. The store page gets only plain progress words.
"""

from __future__ import annotations

from typing import Any

from agent_suite.domain.models import Drafts
from agent_suite.engine.state import WorkflowState
from agent_suite.engine.views import effective_asset_check, settled_device_check

PROGRESS_WORDS = {
    "receive": "Reading your ticket",
    "lookups": "Checking your store and device",
    "understand": "Understanding the problem",
    "diagnose": "Finding the right guide",
    "write": "Preparing the steps",
    "check": "Checking the steps",
}


def store_progress(steps_done: list[str]) -> list[str]:
    seen: list[str] = []
    for step in steps_done:
        words = PROGRESS_WORDS.get(step)
        if words and words not in seen:
            seen.append(words)
    return seen


def drafts_view(drafts: Drafts) -> dict[str, Any]:
    return {
        "check_state": drafts.check_state,
        "store_message": drafts.store_message.text if drafts.store_message else "",
        "l1_note": drafts.l1_note.model_dump() if drafts.l1_note else None,
        "handoff_text": drafts.handoff_text.model_dump() if drafts.handoff_text else None,
        "issues": [i.model_dump() for i in drafts.check_issues],
    }


def case_record(state: WorkflowState) -> dict[str, Any]:
    lookups = state.lookups
    diagnosis = state.diagnosis
    record = state.record
    return {
        "ticket_id": state.ticket_id,
        "mode": state.mode.value,
        "record": {
            "form": record.form.model_dump() if record.form else None,
            "complete": record.complete,
            "completed_how": record.completed_how,
            "missing_facts": record.missing_facts,
            "rounds": [r.model_dump() for r in record.rounds],
            "collected_by_assistant": True,
        },
        "lookups": None
        if lookups is None
        else {
            "store": lookups.store.model_dump() if lookups.store else None,
            "asset_named_in_ticket": lookups.ticket_asset.model_dump() if lookups.ticket_asset else None,
            "asset_check": check.model_dump() if (check := effective_asset_check(lookups)) else None,
            "device": lookups.device.model_dump() if lookups.device else None,
            **settled_device_check(lookups),
            "store_devices": [a.model_dump() for a in lookups.store_assets],
            "priority": lookups.priority,
            "base_priority": lookups.base_priority,
            "priority_overrides": lookups.priority_overrides,
            "sla": lookups.sla.model_dump() if lookups.sla else None,
            "related_tickets": [t.model_dump() for t in lookups.related_tickets],
            "known_issues": [k.model_dump() for k in lookups.known_issues],
            "device_status": lookups.device_status.model_dump() if lookups.device_status else None,
            "unknown_systems": lookups.unknown_systems,
            "in_tested_scope": lookups.in_tested_scope,
        },
        "retrieval": None
        if state.search is None
        else {
            "passes_bar": state.retrieval_passes_bar,
            "keyword_only": state.search.keyword_only,
            "top": [{"doc_id": h.doc_id, "title": h.title, "score": h.score} for h in state.search.hits],
            "unknown_error_codes": state.unknown_error_codes,
        },
        "diagnosis": None
        if diagnosis is None
        else diagnosis.model_dump(exclude={"plan"})
        | {"plan_runbook": diagnosis.plan.runbook if diagnosis.plan else ""},
        "decision": state.decision.model_dump() if state.decision else None,
        "plan": diagnosis.plan.model_dump() if diagnosis and diagnosis.plan else None,
        "plan_check": state.plan_check.model_dump() if state.plan_check else None,
        "drafts": drafts_view(state.drafts),
        "closing_drafts": drafts_view(state.closing_drafts) if state.closing_kind else None,
        "handoff": state.handoff.model_dump() if state.handoff else None,
        "session": {
            "status": state.guided.status,
            "stop_reason": state.guided.stop_reason,
            "answers": [a.model_dump() for a in state.guided.answers],
            "path_changes": state.guided.path_changes,
            "automation": state.automation,
        },
        "outcome": state.outcome.model_dump() if state.outcome else None,
        "failed_step": state.failed_step,
        "errors": [e.model_dump() for e in state.errors],
    }
