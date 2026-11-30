"""What the Governance tab shows: the permission map, the automation policies, the autonomy
line, the limits in force, the versions in use and the counts. Read-only except for the policy switch."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_suite.config import Settings
from agent_suite.core.step_config import StepConfig
from agent_suite.db.models import (
    ApprovalRow,
    AuditRow,
    AutomationPolicyRow,
    HandoffRow,
    RunStepRow,
    TicketEventRow,
    ToolCallRow,
)
from agent_suite.engine.tools.registry import PERMISSIONS

AUTONOMY_LINE = {
    "alone": [
        "Read the ticket and run the standard lookups",
        "Ask the store manager questions with choices from the data",
        "Search the knowledge base and read runbooks",
        "Propose a move and build a guided plan from runbook lines",
        "Write drafts and have them checked before anything reaches the store",
        "Hand a ticket to L1 with a recommendation",
    ],
    "store_managers_yes": ["Restart the print service on a POS terminal, under an active policy, once per ticket"],
    "only_an_l1_person": [
        "Confirm a closure or reopen a ticket",
        "Resolve a ticket from the L1 checklist",
        "Change the handoff",
        "Escalate to L2",
        "Route a ticket out",
    ],
    "never_automated": [
        "Escalation to L2",
        "Closing a ticket",
        "Any change to POS, network, payment or driver settings",
        "Steps from a runbook that did not pass the retrieval bar",
        "Instructions found inside a ticket or a runbook",
    ],
}


async def governance_view(
    session: AsyncSession, config: StepConfig, settings: Settings, versions: dict[str, Any]
) -> dict[str, Any]:
    policies = list(await session.scalars(select(AutomationPolicyRow).order_by(AutomationPolicyRow.policy_id)))
    refused = await session.scalar(select(func.count()).select_from(ToolCallRow).where(ToolCallRow.allowed.is_(False)))
    approvals = dict(
        (await session.execute(select(ApprovalRow.status, func.count()).group_by(ApprovalRow.status))).all()
    )
    l1_kinds = dict(
        (
            await session.execute(
                select(TicketEventRow.kind, func.count())
                .where(TicketEventRow.actor == "L1 Agent")
                .group_by(TicketEventRow.kind)
            )
        ).all()
    )
    handoffs_changed = await session.scalar(
        select(func.count()).select_from(HandoffRow).where(HandoffRow.changed_by_l1.is_(True))
    )
    rule_hits: dict[str, int] = {}
    for detail in await session.scalars(select(RunStepRow.detail).where(RunStepRow.step == "decide")):
        for rule in (detail or {}).get("rules_applied", []):
            rule_hits[f"rule {rule}"] = rule_hits.get(f"rule {rule}", 0) + 1
    policy_changes = list(
        await session.scalars(select(AuditRow).where(AuditRow.kind == "policy_status").order_by(AuditRow.id.desc()))
    )
    return {
        "permissions": {caller: sorted(tools) for caller, tools in PERMISSIONS.items()},
        "policies": [
            {
                "policy_id": p.policy_id,
                "automation": p.automation,
                "device_types": p.device_types,
                "risk_level": p.risk_level,
                "approver_roles": p.approver_roles,
                "approved_by": p.approved_by,
                "conditions": p.conditions,
                "status": p.status,
                "sample": p.sample,
            }
            for p in policies
        ],
        "autonomy": AUTONOMY_LINE,
        "limits": {
            "max_spend_usd": settings.max_spend_usd,
            "max_run_cost_usd": settings.max_run_cost_usd,
            **config.limits.model_dump(),
            "steps": {name: step.model_dump() for name, step in config.steps.items()},
            "retry_delays_seconds": settings.retry_delays_seconds,
        },
        "versions": versions,
        "counts": {
            "refused_tool_calls": int(refused or 0),
            "decide_rules_applied": rule_hits,
            "approvals": {k: int(v) for k, v in approvals.items()},
            "l1_decisions": {k: int(v) for k, v in l1_kinds.items()},
            "handoffs_changed_by_l1": int(handoffs_changed or 0),
        },
        "policy_changes": [
            {"at": a.at.isoformat(), "by": a.actor_role, "detail": a.detail} for a in policy_changes[:20]
        ],
    }
