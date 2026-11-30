"""Structured IT data: tickets, stores, assets, SLAs and known issues. Local stand-in for the platform's data block."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_suite.db.models import AssetRow, KnownIssueRow, SlaRow, StoreRow, TicketEventRow, TicketRow
from agent_suite.domain.models import (
    Asset,
    HistoryEntry,
    KnownIssue,
    RelatedTicket,
    SlaTarget,
    Store,
    Ticket,
    TicketSource,
)

_VERSION = re.compile(r"v?(\d+(?:\.\d+)*)", re.IGNORECASE)


def _iso(value: object) -> str:
    return value.isoformat() if isinstance(value, datetime) else str(value or "")


def store_from_row(row: StoreRow) -> Store:
    return Store(
        store_id=row.store_id,
        store_name=row.store_name,
        city=row.city,
        neighborhood=row.neighborhood,
        store_type=row.store_type,
        region_manager=row.region_manager,
        support_phone=row.support_phone,
    )


def asset_from_row(row: AssetRow) -> Asset:
    return Asset(
        asset_id=row.asset_id,
        store_id=row.store_id,
        asset_type=row.asset_type,
        make=row.make,
        model=row.model,
        system_version=row.system_version,
        serial_number=row.serial_number,
        install_date=_iso(row.install_date),
        last_service_date=_iso(row.last_service_date),
        warranty_expiry=_iso(row.warranty_expiry),
    )


async def ticket_history(session: AsyncSession, ticket_id: str) -> list[HistoryEntry]:
    rows = await session.scalars(
        select(TicketEventRow)
        .where(TicketEventRow.ticket_id == ticket_id, TicketEventRow.kind == "history")
        .order_by(TicketEventRow.timestamp, TicketEventRow.id)
    )
    return [HistoryEntry(timestamp=_iso(r.timestamp), actor=r.actor, note=r.note) for r in rows]


def ticket_from_row(row: TicketRow, history: list[HistoryEntry]) -> Ticket:
    return Ticket(
        ticket_id=row.ticket_id,
        store_id=row.store_id,
        store_name=row.store_name,
        submitted_by=row.submitted_by,
        contact_phone=row.contact_phone,
        date_opened=row.date_opened,
        priority=row.priority,
        category=row.category,
        subcategory=row.subcategory,
        subject=row.subject,
        description=row.description,
        asset_id=row.asset_id,
        system_version=row.system_version,
        tags=list(row.tags or []),
        escalation_flag=row.escalation_flag,
        related_tickets=list(row.related_tickets or []),
        ticket_history=history,
        resolution_notes=row.resolution_notes,
        status=row.pack_status,
        source=TicketSource(row.source),
    )


async def get_ticket(session: AsyncSession, ticket_id: str) -> Ticket | None:
    row = await session.get(TicketRow, ticket_id)
    if row is None:
        return None
    return ticket_from_row(row, await ticket_history(session, ticket_id))


TEST_TAG = "test"


async def find_related_tickets(
    session: AsyncSession, store_id: str, asset_id: str, before: datetime | None, days: int, exclude: str = ""
) -> list[RelatedTicket]:
    """Earlier tickets of the same store, for the same asset when one is given, opened in the window before
    `before`. They come with their notes, as a real L1 agent would read them, and never with name or phone."""
    # A ticket the demo reset tagged as a test is not part of a store's history.
    conditions = [TicketRow.store_id == store_id, TicketRow.ticket_id != exclude, ~TicketRow.tags.contains([TEST_TAG])]
    if asset_id:
        conditions.append(TicketRow.asset_id == asset_id)
    if before is not None:
        conditions.append(TicketRow.date_opened < before)
        conditions.append(TicketRow.date_opened >= before - timedelta(days=days))
    rows = list(
        await session.scalars(
            select(TicketRow).where(and_(*conditions)).order_by(TicketRow.date_opened.desc()).limit(10)
        )
    )
    return [
        RelatedTicket(
            ticket_id=row.ticket_id,
            date_opened=_iso(row.date_opened),
            subject=row.subject,
            category=row.category,
            subcategory=row.subcategory,
            asset_id=row.asset_id,
            status=row.pack_status or row.status,
            resolution_notes=row.resolution_notes or "",
            ticket_history=await ticket_history(session, row.ticket_id),
        )
        for row in rows
    ]


async def get_store(session: AsyncSession, store_id: str) -> Store | None:
    row = await session.get(StoreRow, store_id)
    return store_from_row(row) if row else None


async def get_asset(session: AsyncSession, asset_id: str) -> Asset | None:
    row = await session.get(AssetRow, asset_id)
    return asset_from_row(row) if row else None


async def list_store_assets(session: AsyncSession, store_id: str) -> list[Asset]:
    rows = await session.scalars(select(AssetRow).where(AssetRow.store_id == store_id).order_by(AssetRow.asset_id))
    return [asset_from_row(r) for r in rows]


async def get_sla(session: AsyncSession, priority: str, category: str) -> SlaTarget | None:
    row = await session.get(SlaRow, {"priority": priority, "category": category})
    if row is None:
        return None
    return SlaTarget(
        priority=row.priority,
        category=row.category,
        first_response_minutes=row.first_response_minutes,
        resolution_target_minutes=row.resolution_target_minutes,
        escalation_to_l2_minutes=row.escalation_to_l2_minutes,
    )


def split_system_version(text: str) -> tuple[str, str]:
    """'FoodTech POS v4.2.1' -> ('FoodTech POS', 'v4.2.1'). 'EpsonTM-T88VI v1.12' -> ('EpsonTM-T88VI', 'v1.12')."""
    match = None
    for candidate in _VERSION.finditer(text):
        match = candidate
    if match is None or not text[: match.start()].strip():
        return text.strip(), ""
    return text[: match.start()].strip(), "v" + match.group(1)


async def get_known_issues(session: AsyncSession, system: str, version: str) -> list[KnownIssue]:
    """Known issues for a system, matched on the system name and, when given, on the version prefix."""
    name = system.strip()
    if not name:
        return []
    squashed = name.replace(" ", "").lower()
    rows = await session.scalars(
        select(KnownIssueRow).where(
            or_(KnownIssueRow.system.ilike(name), KnownIssueRow.system.ilike(name.replace("-", " ")))
        )
    )
    candidates = list(rows)
    if not candidates:
        every = await session.scalars(select(KnownIssueRow))
        candidates = [r for r in every if r.system.replace(" ", "").lower() == squashed]
    if version:
        wanted = version.lower().lstrip("v")
        exact = [r for r in candidates if r.version.lower().lstrip("v") == wanted]
        prefix = [r for r in candidates if wanted.startswith(r.version.lower().lstrip("v").rstrip("x").rstrip("."))]
        candidates = exact or prefix
    return [
        KnownIssue(
            system=r.system,
            version=r.version,
            release_date=r.release_date,
            known_bugs=r.known_bugs,
            patch_available=r.patch_available,
            notes=r.notes,
        )
        for r in candidates
    ]


async def known_system_names(session: AsyncSession) -> set[str]:
    """Every system the data knows: from the version matrix and from the asset list."""
    names = {r.lower() for r in await session.scalars(select(KnownIssueRow.system).distinct())}
    for make, version in (await session.execute(select(AssetRow.make, AssetRow.system_version).distinct())).all():
        names.add(make.lower())
        names.add(split_system_version(version)[0].lower())
    return names


async def create_ticket(session: AsyncSession, ticket: Ticket, now: datetime) -> str:
    """The intake of the ticketing system: a new ticket from the form, an imported JSON or a title and text.
    Missing fields stay empty; a ticket with no opening time is opened now."""
    session.add(
        TicketRow(
            ticket_id=ticket.ticket_id,
            store_id=ticket.store_id,
            store_name=ticket.store_name,
            submitted_by=ticket.submitted_by,
            contact_phone=ticket.contact_phone,
            date_opened=ticket.date_opened or now,
            priority=ticket.priority,
            category=ticket.category,
            subcategory=ticket.subcategory,
            subject=ticket.subject,
            description=ticket.description,
            asset_id=ticket.asset_id,
            system_version=ticket.system_version,
            tags=ticket.tags,
            escalation_flag=None,
            related_tickets=ticket.related_tickets,
            resolution_notes=None,
            pack_status="",
            source=ticket.source.value,
            status="open",
        )
    )
    for entry in ticket.ticket_history:
        stamp = datetime.fromisoformat(entry.timestamp) if entry.timestamp else now
        session.add(
            TicketEventRow(
                ticket_id=ticket.ticket_id, timestamp=stamp, actor=entry.actor, kind="history", note=entry.note
            )
        )
    await session.flush()
    return ticket.ticket_id
