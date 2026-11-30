"""Ticketing and automation actions: local stand-in for the platform's tooling endpoints.

Every action takes an idempotency key made of the run id, the step and a sequence number. A repeat with
the same key returns the first result and does nothing more, because a workflow node runs again from its
first line after a wait.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agent_suite.db.models import (
    ActionKeyRow,
    ApprovalRow,
    AutomationPolicyRow,
    AutomationRunRow,
    HandoffRow,
    TicketEventRow,
    TicketRow,
)
from agent_suite.domain.exceptions import ActionRefusedError, NotFoundError
from agent_suite.domain.models import Actor, AutomationPolicy, EventKind, Handoff
from agent_suite.services.platform import devices

UPDATABLE_TICKET_FIELDS = {"status", "priority", "category", "subcategory", "asset_id", "owner_level"}


async def _once(
    session: AsyncSession, key: str | None, action: str, run: Callable[[], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    if key is None:
        return await run()
    existing = await session.get(ActionKeyRow, key)
    if existing is not None:
        return {**existing.result, "repeated": True}
    result = await run()
    await session.execute(insert(ActionKeyRow).values(key=key, action=action, result=result).on_conflict_do_nothing())
    return result


async def _ticket(session: AsyncSession, ticket_id: str) -> TicketRow:
    row = await session.get(TicketRow, ticket_id)
    if row is None:
        raise NotFoundError(f"Ticket {ticket_id} does not exist.")
    return row


def _event(
    ticket_id: str, actor: str, kind: EventKind, note: str, data: dict[str, Any] | None = None
) -> TicketEventRow:
    return TicketEventRow(ticket_id=ticket_id, actor=actor, kind=kind.value, note=note, data=data or {})


async def post_comment(session: AsyncSession, ticket_id: str, actor: str, text: str, key: str | None) -> dict[str, Any]:
    async def run() -> dict[str, Any]:
        await _ticket(session, ticket_id)
        event = _event(ticket_id, actor, EventKind.COMMENT, text)
        session.add(event)
        await session.flush()
        return {"event_id": event.id}

    return await _once(session, key, "post_comment", run)


async def update_ticket(
    session: AsyncSession, ticket_id: str, fields: dict[str, Any], actor: str, key: str | None
) -> dict[str, Any]:
    unknown = set(fields) - UPDATABLE_TICKET_FIELDS
    if unknown:
        raise ActionRefusedError(f"These ticket fields cannot be changed: {sorted(unknown)}")

    async def run() -> dict[str, Any]:
        row = await _ticket(session, ticket_id)
        before = {name: getattr(row, name) for name in fields}
        for name, value in fields.items():
            setattr(row, name, value)
        session.add(
            _event(
                ticket_id,
                actor,
                EventKind.STATUS_CHANGE,
                f"Updated {', '.join(sorted(fields))}",
                {
                    "before": before,
                    "after": fields,
                },
            )
        )
        await session.flush()
        return {"updated": sorted(fields)}

    return await _once(session, key, "update_ticket", run)


async def save_handoff(session: AsyncSession, run_id: str, ticket_id: str, handoff: Handoff, check_state: str) -> int:
    row = HandoffRow(
        run_id=run_id,
        ticket_id=ticket_id,
        asset_id=handoff.asset_id,
        error_text=handoff.error_text,
        steps_tried=handoff.steps_tried,
        store_impact=handoff.store_impact,
        summary=handoff.summary,
        recommendation=handoff.recommendation,
        complete=handoff.complete,
        missing_fields=handoff.missing_fields,
        check_state=check_state,
    )
    session.add(row)
    await session.flush()
    return row.id


async def hand_to_l1(
    session: AsyncSession, ticket_id: str, run_id: str, package: dict[str, Any], key: str | None
) -> dict[str, Any]:
    """Put the ticket in L1's hands with the package the run built. L1 owns every ticket."""

    async def run() -> dict[str, Any]:
        row = await _ticket(session, ticket_id)
        row.status = package.get("ticket_status", "with_l1")
        row.owner_level = "L1"
        handoff_id = None
        if package.get("handoff"):
            handoff = Handoff.model_validate(package["handoff"])
            handoff_id = await save_handoff(
                session, run_id, ticket_id, handoff, package.get("check_state", "not_checked")
            )
        session.add(
            _event(
                ticket_id,
                Actor.AI_ASSISTANT.value,
                EventKind.HANDOVER,
                package.get("reason", "Handed to L1."),
                {
                    "run_id": run_id,
                    "recommendation": package.get("recommendation", "none"),
                    "handoff_id": handoff_id,
                    "draft_only": bool(package.get("draft_only")),
                    "urgent": bool(package.get("urgent")),
                    "assistant_unavailable": bool(package.get("assistant_unavailable")),
                    "check_state": package.get("check_state", "not_checked"),
                    "priority": package.get("priority", ""),
                    "top_runbooks": package.get("top_runbooks", []),
                },
            )
        )
        await session.flush()
        return {"ticket_status": row.status, "handoff_id": handoff_id}

    return await _once(session, key, "hand_to_l1", run)


async def get_automation_policy(session: AsyncSession, automation: str, asset_type: str) -> AutomationPolicy | None:
    rows = await session.scalars(select(AutomationPolicyRow).where(AutomationPolicyRow.automation == automation))
    for row in rows:
        if asset_type in (row.device_types or []):
            return AutomationPolicy(
                policy_id=row.policy_id,
                automation=row.automation,
                device_types=list(row.device_types),
                risk_level=row.risk_level,
                approver_roles=list(row.approver_roles),
                approved_by=row.approved_by,
                approved_on=row.approved_on,
                conditions=list(row.conditions),
                status="active" if row.status == "active" else "suspended",
                sample=row.sample,
            )
    return None


async def request_approval(
    session: AsyncSession,
    *,
    run_id: str,
    ticket_id: str,
    kind: str,
    requested_from: str,
    policy_ref: str,
    reason: str,
    payload: dict[str, Any],
    expires_at: datetime | None,
    key: str | None,
) -> dict[str, Any]:
    async def run() -> dict[str, Any]:
        approval_id = f"APR-{uuid.uuid4().hex[:12]}"
        session.add(
            ApprovalRow(
                approval_id=approval_id,
                run_id=run_id,
                ticket_id=ticket_id,
                kind=kind,
                requested_from=requested_from,
                policy_ref=policy_ref,
                reason=reason,
                payload=payload,
                status="pending",
                expires_at=expires_at,
            )
        )
        session.add(
            _event(
                ticket_id, Actor.AI_ASSISTANT.value, EventKind.APPROVAL, f"Asked {requested_from} to approve: {reason}"
            )
        )
        await session.flush()
        return {"approval_id": approval_id}

    return await _once(session, key, "request_approval", run)


async def decide_approval(
    session: AsyncSession, approval_id: str, status: str, decided_by: str, now: datetime
) -> dict[str, Any]:
    row = await session.get(ApprovalRow, approval_id)
    if row is None:
        raise NotFoundError(f"Approval {approval_id} does not exist.")
    if row.status != "pending":
        return {"status": row.status, "repeated": True}
    row.status = status
    row.decided_by = decided_by
    row.decided_at = now
    session.add(_event(row.ticket_id, decided_by, EventKind.APPROVAL, f"Approval {status}"))
    await session.flush()
    return {"status": status}


async def automation_runs_for_ticket(session: AsyncSession, ticket_id: str) -> int:
    return int(await session.scalar(select(func.count()).where(AutomationRunRow.ticket_id == ticket_id)) or 0)


async def run_automation(
    session: AsyncSession,
    *,
    automation: str,
    target_asset_id: str,
    printer_asset_id: str,
    approval_id: str,
    run_id: str,
    ticket_id: str,
    now: datetime,
    max_attempts: int,
    key: str | None,
) -> dict[str, Any]:
    """Run an approved automation. Refuses without a live approval, an active policy, or with an attempt used up."""

    async def run() -> dict[str, Any]:
        approval = await session.get(ApprovalRow, approval_id)
        if approval is None or approval.kind != "automation" or approval.ticket_id != ticket_id:
            raise ActionRefusedError("There is no approval for this automation on this ticket.")
        if approval.status != "approved":
            raise ActionRefusedError(f"The approval is {approval.status}, not approved.")
        if approval.expires_at is not None and approval.expires_at <= now:
            raise ActionRefusedError("The approval has expired and must be asked again.")
        policy = await get_automation_policy(session, automation, "Receipt Printer")
        if policy is None or policy.status != "active":
            raise ActionRefusedError("The automation policy is not active.")
        if await automation_runs_for_ticket(session, ticket_id) >= max_attempts:
            raise ActionRefusedError("The automation already ran on this ticket.")
        before, after = await devices.restart_print_service(session, printer_asset_id, now)
        improved = after is not None and after.print_service_state == "running" and (after.queued_jobs or 0) == 0
        status = "succeeded" if improved else "no_effect"
        session.add(
            AutomationRunRow(
                run_id=run_id,
                ticket_id=ticket_id,
                automation=automation,
                asset_id=target_asset_id,
                approval_id=approval_id,
                status=status,
                before=before.model_dump() if before else {},
                after=after.model_dump() if after else {},
                simulated=True,
            )
        )
        session.add(
            _event(
                ticket_id,
                Actor.AI_ASSISTANT.value,
                EventKind.COMMENT,
                f"The print service on {target_asset_id} was restarted with your approval (simulated). "
                + ("It is running again." if improved else "The status did not change."),
            )
        )
        await session.flush()
        return {
            "status": status,
            "before": before.model_dump() if before else None,
            "after": after.model_dump() if after else None,
            "simulated": True,
        }

    return await _once(session, key, "run_automation", run)


# --- Actions only an L1 or L2 person may take ------------------------------------------------


async def set_ticket_status(
    session: AsyncSession, ticket_id: str, status: str, owner_level: str, actor: str, kind: EventKind, note: str
) -> None:
    row = await _ticket(session, ticket_id)
    row.status = status
    row.owner_level = owner_level
    session.add(_event(ticket_id, actor, kind, note, {"status": status}))
    await session.flush()


async def latest_handoff(session: AsyncSession, ticket_id: str) -> HandoffRow | None:
    return await session.scalar(
        select(HandoffRow).where(HandoffRow.ticket_id == ticket_id).order_by(HandoffRow.id.desc()).limit(1)
    )


async def has_handoff(session: AsyncSession, ticket_id: str) -> bool:
    return await latest_handoff(session, ticket_id) is not None


async def update_handoff_by_l1(session: AsyncSession, ticket_id: str, run_id: str, handoff: Handoff) -> HandoffRow:
    row = await latest_handoff(session, ticket_id)
    if row is None:
        await save_handoff(session, run_id, ticket_id, handoff, "written_by_l1")
        row = await latest_handoff(session, ticket_id)
        assert row is not None
    changed = {
        name: {"before": getattr(row, name), "after": getattr(handoff, name)}
        for name in ("asset_id", "error_text", "steps_tried", "store_impact", "summary", "recommendation")
        if getattr(row, name) != getattr(handoff, name)
    }
    for name in ("asset_id", "error_text", "steps_tried", "store_impact", "summary", "recommendation"):
        setattr(row, name, getattr(handoff, name))
    row.complete = handoff.complete
    row.missing_fields = handoff.missing_fields
    if changed:
        row.changed_by_l1 = True
        session.add(
            _event(
                ticket_id,
                Actor.L1_AGENT.value,
                EventKind.INTERNAL_NOTE,
                "L1 changed the handoff.",
                {"changes": changed},
            )
        )
    await session.flush()
    return row


async def escalate_to_l2(session: AsyncSession, ticket_id: str, now: datetime, note: str) -> None:
    row = await latest_handoff(session, ticket_id)
    if row is None:
        raise ActionRefusedError("A handoff is needed before escalating to L2.")
    row.sent_to_l2_at = now
    await set_ticket_status(session, ticket_id, "escalated", "L2", Actor.L1_AGENT.value, EventKind.ESCALATION, note)


async def report_back(session: AsyncSession, ticket_id: str, outcome: str, note: str) -> None:
    row = await latest_handoff(session, ticket_id)
    if row is not None:
        row.l2_report = {"outcome": outcome, "note": note}
    await set_ticket_status(
        session,
        ticket_id,
        "waiting_closure",
        "L1",
        Actor.L2_ENGINEER.value,
        EventKind.INTERNAL_NOTE,
        f"L2 report: {outcome}. {note}",
    )
