"""Demo reset: the simulated device reading goes back to the seed (print service stopped, 3 jobs queued, valid
for two hours from now), and the sample tickets that demo runs touched are open again, with their simulated fix
runs and approvals cleared, so the one-fix-per-ticket rule lets the demo run again. Every ticket raised while
testing (from the store form, Test a ticket or the folder runner) is closed and tagged as a test, so it leaves
L1's queue and is not read as the store's history: otherwise each test run would look like another unresolved
report of the same problem and push the next one towards escalation. Runs, their records and the spend stay,
because the spending cap and the stats count them."""

from __future__ import annotations

import asyncio

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from agent_suite.config import get_settings
from agent_suite.db.loader import reset_demo_device_status
from agent_suite.db.models import ApprovalRow, AutomationRunRow, RunRow, TicketEventRow, TicketRow
from agent_suite.db.session import get_sessionmaker, get_sync_engine
from agent_suite.services.platform.data import TEST_TAG


def _reset_device_status() -> int:
    with Session(get_sync_engine()) as session:
        count = reset_demo_device_status(session, get_settings().seeds_dir)
        session.commit()
    return count


async def reset_demo() -> dict[str, int]:
    readings = await asyncio.to_thread(_reset_device_status)
    async with get_sessionmaker()() as session:
        touched = select(RunRow.ticket_id).where(RunRow.purpose == "demo")
        result = await session.execute(
            update(TicketRow)
            .where(TicketRow.ticket_id.in_(touched), TicketRow.source == "sample")
            .values(status="open", owner_level="L1")
        )
        samples = select(TicketRow.ticket_id).where(TicketRow.ticket_id.in_(touched), TicketRow.source == "sample")
        fixes = await session.execute(delete(AutomationRunRow).where(AutomationRunRow.ticket_id.in_(samples)))
        await session.execute(delete(ApprovalRow).where(ApprovalRow.ticket_id.in_(samples)))
        tests = list(await session.scalars(select(TicketRow).where(TicketRow.source != "sample")))
        closed = 0
        for ticket in tests:
            if TEST_TAG not in (ticket.tags or []):
                ticket.tags = [*(ticket.tags or []), TEST_TAG]
            if ticket.status != "closed":
                ticket.status = "closed"
                closed += 1
                session.add(
                    TicketEventRow(
                        ticket_id=ticket.ticket_id,
                        actor="System",
                        kind="status",
                        note="Closed by the demo reset: a ticket raised while testing.",
                    )
                )
        await session.commit()
    return {
        "device_readings": readings,
        "tickets_reopened": int(getattr(result, "rowcount", 0) or 0),
        "simulated_fixes_cleared": int(getattr(fixes, "rowcount", 0) or 0),
        "test_tickets_closed": closed,
    }
