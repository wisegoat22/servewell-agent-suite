"""Actions are safe to repeat: the same key twice posts one comment and runs one automation (plan 18, unit 13)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from agent_suite.core.clock import get_clock
from agent_suite.db.models import AutomationRunRow, TicketEventRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.services.platform.local import LocalPlatform
from tests.helpers import insert_ticket, new_id


async def _count(model: type, ticket_id: str, kind: str | None = None) -> int:
    async with get_sessionmaker()() as session:
        query = select(func.count()).select_from(model).where(model.ticket_id == ticket_id)
        if kind is not None:
            query = query.where(TicketEventRow.kind == kind)
        return int(await session.scalar(query) or 0)


async def test_same_key_posts_one_comment(platform: LocalPlatform) -> None:
    ticket_id = await insert_ticket()
    key = f"{new_id('RUN')}:act:1"
    first = await platform.post_comment(ticket_id, "AI Assistant", "hello", key)
    second = await platform.post_comment(ticket_id, "AI Assistant", "hello", key)
    assert second.get("repeated") is True
    assert first["event_id"] == second["event_id"]
    assert await _count(TicketEventRow, ticket_id, "comment") == 1


async def test_same_key_runs_one_automation(platform: LocalPlatform) -> None:
    ticket_id = await insert_ticket()
    run_id = new_id("RUN")
    approval = await platform.request_approval(
        run_id=run_id,
        ticket_id=ticket_id,
        kind="automation",
        requested_from="store_manager",
        policy_ref="POL-AUTO-001",
        reason="Print service stopped",
        payload={},
        expires_at=get_clock().now() + timedelta(minutes=10),
        key=f"{run_id}:act:1",
    )
    await platform.decide_approval(approval["approval_id"], "approved", "Store Manager")
    kwargs = {
        "automation": "restart_print_service",
        "target_asset_id": "POS-0048-T1",
        "printer_asset_id": "PRN-0048-P1",
        "approval_id": approval["approval_id"],
        "run_id": run_id,
        "ticket_id": ticket_id,
        "key": f"{run_id}:automation:1",
    }
    await platform.run_automation(**kwargs)
    again = await platform.run_automation(**kwargs)
    assert again.get("repeated") is True
    assert await _count(AutomationRunRow, ticket_id) == 1
