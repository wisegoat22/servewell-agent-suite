"""Small helpers shared by tests."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import event

from agent_suite.db.models import TicketRow
from agent_suite.db.session import get_sessionmaker


def new_id(prefix: str = "TST") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@contextmanager
def sent_queries() -> Iterator[list[str]]:
    """Every SQL statement the app sends while the block runs."""
    sent: list[str] = []
    engine = get_sessionmaker().kw["bind"].sync_engine

    def note(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        sent.append(statement)

    event.listen(engine, "before_cursor_execute", note)
    try:
        yield sent
    finally:
        event.remove(engine, "before_cursor_execute", note)


async def insert_ticket(**fields: Any) -> str:
    """Insert a ticket straight into the table. Ids start with INC-8 so they never clash with samples."""
    ticket_id = fields.pop("ticket_id", f"INC-8{uuid.uuid4().int % 10**6:06d}")
    values: dict[str, Any] = {
        "ticket_id": ticket_id,
        "store_id": "SW-0048",
        "store_name": "ServeWell - SG Highway",
        "submitted_by": "Test Person",
        "contact_phone": "+91-90000-11111",
        "date_opened": datetime(2026, 1, 7, 13, 6, tzinfo=UTC),
        "priority": "P3",
        "category": "Printers",
        "subcategory": "Printer Offline",
        "subject": "Receipt printer not printing",
        "description": "The receipt printer stopped printing.",
        "asset_id": "PRN-0048-P1",
        "system_version": "EpsonTM-T88VI v1.12",
        "tags": [],
        "escalation_flag": False,
        "related_tickets": [],
        "resolution_notes": None,
        "pack_status": "Open",
        "source": "form",
        **fields,
    }
    async with get_sessionmaker()() as session:
        session.add(TicketRow(**values))
        await session.commit()
    return ticket_id
