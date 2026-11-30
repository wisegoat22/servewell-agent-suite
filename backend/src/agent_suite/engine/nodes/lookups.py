"""The standard lookups, run as code before any model call.

They live in a node of their own, so the failure path still has these facts when the model is down. Every
lookup goes through the tool gateway and is recorded. Device status is switched off in one-pass runs and in
the scorecard, so no score depends on a simulated reading.
"""

from __future__ import annotations

from typing import Any

from agent_suite.domain.models import Asset, AssetCheck, KnownIssue, LookupContext, RelatedTicket, RunMode, Ticket
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.guardrails.scope import (
    ASSET_TYPE_CATEGORY,
    ASSET_TYPE_FAMILY,
    TESTED_FAMILY,
    check_asset,
    is_printer_ticket,
    unknown_systems,
)
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.priority import DEFAULT_PRIORITY, DEFAULT_SOURCE, TICKET_FIELD, apply_priority_rules
from agent_suite.engine.state import WorkflowState
from agent_suite.engine.tools.registry import ToolContext, ToolGateway
from agent_suite.services.llm_gateway import StepMeter
from agent_suite.services.platform.data import split_system_version

CALLER = "lookups"
GENERAL_CATEGORY = "General"


def tool_context(state: WorkflowState) -> ToolContext:
    assert state.ticket is not None
    return ToolContext(
        run_id=state.run_id,
        ticket_id=state.ticket_id,
        store_id=state.ticket.store_id,
        hide_history=state.hide_history,
        device_status_enabled=state.mode == RunMode.INTERACTIVE and state.purpose != "scorecard",
        ticket_opened_at=state.ticket.date_opened,
        device_family=state.record.form.device_family if state.record.form else "",
    )


async def asset_lookup(
    tools: ToolGateway, asset_id: str, store_id: str, category: str
) -> tuple[Asset | None, AssetCheck]:
    if not asset_id:
        return None, check_asset("", None, store_id, category)
    view = await tools.call(CALLER, "get_asset", {"asset_id": asset_id})
    if isinstance(view, Asset):
        return view, check_asset(asset_id, view, store_id, category)
    if view.get("exists"):
        foreign = AssetCheck(
            asset_id=asset_id,
            exists=True,
            same_store=False,
            right_type=False,
            valid=False,
            reason="The asset belongs to another store. No facts from it are used.",
        )
        return None, foreign
    return None, check_asset(asset_id, None, store_id, category)


async def known_issues_for(tools: ToolGateway, system_version: str) -> list[KnownIssue]:
    system, version = split_system_version(system_version)
    if not system:
        return []
    issues: list[KnownIssue] = await tools.call(CALLER, "get_known_issues", {"system": system, "version": version})
    return issues


HISTORY_DAYS = 30


async def earlier_tickets(tools: ToolGateway, asset_id: str) -> list[RelatedTicket]:
    """The store's earlier tickets in the last 30 days: for one device, or for the whole store when none is known."""
    related: list[RelatedTicket] = await tools.call(
        CALLER, "find_related_tickets", {"asset_id": asset_id, "days": HISTORY_DAYS}
    )
    return related


def same_issue_count(related: list[RelatedTicket], asset: Asset | None, subcategory: str) -> int:
    """Earlier tickets that count as the same issue: on the same device, or with the same subcategory."""
    return sum(
        1
        for r in related
        if (asset is not None and r.asset_id == asset.asset_id) or (subcategory and r.subcategory == subcategory)
    )


def category_for(ticket: Ticket, asset: Asset | None) -> str:
    if ticket.category:
        return ticket.category
    if asset is not None:
        return ASSET_TYPE_CATEGORY.get(asset.asset_type, GENERAL_CATEGORY)
    return GENERAL_CATEGORY


async def build_lookups(state: WorkflowState, deps: RunDeps) -> LookupContext:
    ticket = state.ticket
    assert ticket is not None
    tools = deps.tools(tool_context(state))
    store = await tools.call(CALLER, "get_store", {})
    store_assets: list[Asset] = await tools.call(CALLER, "list_store_assets", {})
    asset, asset_check = await asset_lookup(tools, ticket.asset_id, ticket.store_id, ticket.category)
    category = category_for(ticket, asset if asset_check.valid else None)

    related = await earlier_tickets(tools, asset.asset_id if asset and asset_check.valid else "")
    same_issue = same_issue_count(related, asset, ticket.subcategory)
    version_text = asset.system_version if asset is not None and asset_check.valid else ticket.system_version
    known = await known_issues_for(tools, version_text)
    unknown: list[str] = []
    if ticket.system_version:  # every known name is read for this, so only when the ticket names a system
        known_names = await deps.platform.known_system_names()
        unknown = unknown_systems([split_system_version(ticket.system_version)[0]], known_names)

    priority = apply_priority_rules(
        ticket.priority or DEFAULT_PRIORITY,
        opened=ticket.date_opened,
        store_type=store.store_type if store else "",
        same_issue_earlier_30_days=same_issue,
        known_issues=known,
    )
    sla = await tools.call(CALLER, "get_sla", {"priority": priority.final, "category": category})
    if sla is None and category != GENERAL_CATEGORY:
        sla = await tools.call(CALLER, "get_sla", {"priority": priority.final, "category": GENERAL_CATEGORY})

    device_status = None
    if asset is not None and asset_check.valid:
        device_status = await tools.call(CALLER, "get_device_status", {"asset_id": asset.asset_id})

    family = ASSET_TYPE_FAMILY.get(asset.asset_type, "") if asset is not None and asset_check.valid else ""
    return LookupContext(
        store=store,
        ticket_asset=asset,
        ticket_asset_check=asset_check,
        device=asset if asset_check.valid else None,
        device_check=asset_check if asset_check.valid else None,
        store_assets=store_assets,
        category_used=category,
        sla=sla,
        base_priority=priority.base,
        base_priority_source=TICKET_FIELD if ticket.priority else DEFAULT_SOURCE,
        priority=priority.final,
        priority_overrides=priority.overrides,
        related_tickets=related,
        same_issue_count_30_days=same_issue,
        known_issues=known,
        device_status=device_status,
        unknown_systems=unknown,
        in_tested_scope=family == TESTED_FAMILY or is_printer_ticket(ticket.category, ticket.subcategory),
        description_cut=len(ticket.description) > deps.config.limits.description_chars,
    )


@step_node("lookups")
async def lookups(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    context = await build_lookups(state, deps)
    check = context.ticket_asset_check
    status = context.device_status
    parts = [
        f"Store {context.store.store_name if context.store else 'not found'}",
        f"asset {check.asset_id}: {'valid' if check.valid else 'not valid'}"
        if check and check.asset_id
        else "no device named in the ticket",
        f"priority {context.base_priority} to {context.priority}",
        f"SLA {context.sla.first_response_minutes} min first response" if context.sla else "no SLA found",
    ]
    if status is not None and status.available:
        parts.append(
            f"device status (simulated): service {status.print_service_state}, {status.queued_jobs} job(s) queued"
        )
    return {
        "lookups": context,
        SUMMARY: "; ".join(parts),
        DETAIL: {
            "asset_check": check.model_dump() if check else None,
            "priority_overrides": context.priority_overrides,
            "related_tickets": [r.ticket_id for r in context.related_tickets],
            "known_issues": len(context.known_issues),
            "unknown_systems": context.unknown_systems,
            "in_tested_scope": context.in_tested_scope,
        },
    }
