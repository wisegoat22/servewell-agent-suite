"""Step 2, Understand (code check): is the ticket record complete?

It re-runs the device lookups when the record settles on a device other than the one the ticket names, takes
the category from the text when the ticket had none (and looks the SLA up again), applies the base priority
from an impact answer, then checks the four facts. An incomplete record goes back to the agent once while
question rounds are left; after that the ticket goes to L1. In a one-pass run nobody can answer, so the run
carries on to Diagnose with the facts the ticket gives.
"""

from __future__ import annotations

from typing import Any

from agent_suite.domain.models import LookupContext, Outcome, RunMode, TicketRecord, UnderstandForm
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.guardrails.record_check import FACT_LABELS, check_record
from agent_suite.engine.guardrails.scope import ASSET_TYPE_FAMILY, TESTED_FAMILY
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.nodes.lookups import (
    CALLER,
    GENERAL_CATEGORY,
    asset_lookup,
    earlier_tickets,
    known_issues_for,
    same_issue_count,
    tool_context,
)
from agent_suite.engine.priority import (
    DEFAULT_PRIORITY,
    DEFAULT_SOURCE,
    IMPACT_PRIORITY,
    STORE_ANSWER,
    TICKET_WORDS,
    apply_priority_rules,
    impact_from_ticket,
)
from agent_suite.engine.state import WorkflowState
from agent_suite.engine.tools.registry import ToolGateway
from agent_suite.services.llm_gateway import StepMeter


async def refresh_lookups(state: WorkflowState, tools: ToolGateway, form: UnderstandForm | None) -> LookupContext:
    lookups = state.lookups
    ticket = state.ticket
    assert lookups is not None and ticket is not None
    lookups = lookups.model_copy(deep=True)
    if form is not None and form.device.status == "known" and form.device_asset_id:
        current = lookups.device.asset_id if lookups.device else ""
        if form.device_asset_id != current:
            asset, check = await asset_lookup(tools, form.device_asset_id, ticket.store_id, ticket.category)
            lookups.device = asset if check.valid else None
            lookups.device_check = check
            if asset is not None and check.valid:
                # The device is known only now, so its own earlier tickets are looked up now: a repeat report counts
                # the same whether the ticket named the device or the store manager confirmed it later.
                lookups.related_tickets = await earlier_tickets(tools, asset.asset_id)
                lookups.same_issue_count_30_days = same_issue_count(lookups.related_tickets, asset, ticket.subcategory)
                lookups.known_issues = await known_issues_for(tools, asset.system_version)
                lookups.device_status = await tools.call(CALLER, "get_device_status", {"asset_id": asset.asset_id})
                lookups.in_tested_scope = (
                    ASSET_TYPE_FAMILY.get(asset.asset_type) == TESTED_FAMILY or lookups.in_tested_scope
                )
    if lookups.impact_level_source != STORE_ANSWER:
        # The level the ticket's own words show counts when the store manager chose none. It sets the base priority
        # only for a ticket without a priority of its own.
        level = (
            impact_from_ticket(form.impact_level, form.impact_quote, ticket.subject, ticket.description) if form else ""
        )
        lookups.impact_level = level
        lookups.impact_level_source = TICKET_WORDS if level else ""
        lookups.impact_quote = form.impact_quote.strip() if form is not None and level else ""
        if not ticket.priority and level:
            lookups.base_priority, lookups.base_priority_source = IMPACT_PRIORITY[level], TICKET_WORDS
        elif not ticket.priority and lookups.base_priority_source == TICKET_WORDS:
            lookups.base_priority, lookups.base_priority_source = DEFAULT_PRIORITY, DEFAULT_SOURCE
    category = lookups.category_used
    if not ticket.category and form is not None and form.category_from_text != "Unknown":
        category = form.category_from_text
    store_type = lookups.store.store_type if lookups.store else ""
    priority = apply_priority_rules(
        lookups.base_priority,
        opened=ticket.date_opened,
        store_type=store_type,
        same_issue_earlier_30_days=lookups.same_issue_count_30_days,
        known_issues=lookups.known_issues,
    )
    if category != lookups.category_used or priority.final != lookups.priority:
        sla = await tools.call(CALLER, "get_sla", {"priority": priority.final, "category": category})
        if sla is None:
            sla = await tools.call(CALLER, "get_sla", {"priority": priority.final, "category": GENERAL_CATEGORY})
        lookups.sla = sla
    lookups.category_used = category
    lookups.priority = priority.final
    lookups.priority_overrides = priority.overrides
    return lookups


@step_node("completeness")
async def completeness(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    form = state.record.form
    lookups = await refresh_lookups(state, deps.tools(tool_context(state)), form)
    device_check = lookups.device_check if form is not None and form.device.status == "known" else None
    check = check_record(form, device_check)
    asked = any(r.mode == "asked" and r.answers for r in state.record.rounds)
    how = "from_ticket" if check.complete and not asked else "after_questions" if check.complete else "not_complete"
    record = TicketRecord(
        form=form,
        rounds=state.record.rounds,
        complete=check.complete,
        completed_how=how,
        missing_facts=check.missing,
    )
    update: dict[str, Any] = {"lookups": lookups, "record": record}
    detail = {"complete": check.complete, "missing": check.missing, "reasons": check.reasons}
    interactive = state.mode == RunMode.INTERACTIVE

    if form is not None and not form.is_it_issue:
        update.update({"route": "not_it", SUMMARY: "Not an IT issue: the ticket goes to L1 to be routed out"})
    elif check.complete or not interactive:
        summary = "The ticket record is complete" if check.complete else "Incomplete record; one-pass run carries on"
        update.update({"route": "diagnose", SUMMARY: summary})
    elif (
        not state.sent_back_once
        and state.question_rounds_used < deps.config.limits.question_rounds
        and form is not None
    ):
        missing = "; ".join(FACT_LABELS[m] for m in check.missing)
        note = (
            "The ticket record is not complete yet. Still missing: "
            f"{missing}. Ask the store manager about these one at a time if a lookup cannot answer them, "
            "then return the UnderstandForm."
        )
        messages = [*state.understand_messages, {"role": "user", "content": [{"type": "text", "text": note}]}]
        update.update(
            {
                "understand_messages": messages,
                "sent_back_once": True,
                "route": "turn",
                SUMMARY: f"Record incomplete; sent back to the agent once ({', '.join(check.missing)})",
            }
        )
    else:
        outcome = Outcome(kind="record_incomplete", reason="The ticket record is still incomplete after the questions.")
        update.update({"route": "to_l1", "outcome": outcome, SUMMARY: "Record still incomplete: the ticket goes to L1"})
    update[DETAIL] = detail
    return update
