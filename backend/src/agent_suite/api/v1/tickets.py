"""Raising tickets, the sample list, and starting runs."""

from __future__ import annotations

import uuid
from functools import lru_cache

from fastapi import APIRouter, status
from sqlalchemy import select

from agent_suite.api.deps import IdentityDep, PlatformDep, RunnerDep
from agent_suite.api.schemas.tickets import RunStart, RunStarted, SampleTicket, TicketCreate, TicketCreated
from agent_suite.config import get_settings
from agent_suite.db.models import TicketRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.exceptions import NotFoundError, ValidationFailedError
from agent_suite.domain.models import Role, RunMode, Ticket, TicketSource
from agent_suite.evaluation.dataset import is_pos_offline_ticket, is_printer_ticket, load_chaos_types

router = APIRouter(tags=["tickets"])

DEMO_TICKETS = ("INC-00316", "INC-00162", "INC-00226", "INC-00288")
# Samples we wrote in plain words (data/seeds/plain_sample_tickets.json); they have no answer key.
PLAIN_TAG = "plain_language"


@lru_cache(maxsize=1)
def chaos_types() -> dict[str, str]:
    return load_chaos_types(get_settings().pack_dir)


def sample_kind(ticket: Ticket) -> str:
    if ticket.ticket_id in DEMO_TICKETS:
        return "demo"
    if PLAIN_TAG in ticket.tags:
        return "plain"
    if ticket.ticket_id in chaos_types():
        return "trick"
    if is_printer_ticket(ticket):
        return "printers"
    if is_pos_offline_ticket(ticket):
        return "pos_offline"
    return "other"


def new_ticket_id() -> str:
    return f"INC-9{uuid.uuid4().int % 10**6:06d}"


@router.post("/tickets", response_model=TicketCreated, status_code=status.HTTP_201_CREATED)
async def create_ticket(body: TicketCreate, identity: IdentityDep, platform: PlatformDep) -> TicketCreated:
    if body.ticket_json is not None:
        imported = Ticket.model_validate(body.ticket_json)
        ticket = imported.model_copy(update={"ticket_id": new_ticket_id(), "source": TicketSource.IMPORT})
    elif body.subject.strip() or body.description.strip():
        source = TicketSource.FORM if body.store_id else TicketSource.FREE_TEXT
        ticket = Ticket(
            ticket_id=new_ticket_id(),
            store_id=body.store_id,
            subject=body.subject.strip(),
            description=body.description.strip(),
            asset_id=body.asset_id,
            submitted_by=body.submitted_by,
            contact_phone=body.contact_phone,
            source=source,
        )
    else:
        raise ValidationFailedError("A ticket needs a subject or a description, or a ticket JSON.")
    if ticket.store_id:
        identity.require_store(ticket.store_id)
        store = await platform.get_store(ticket.store_id)
        if store is None:
            raise NotFoundError(f"There is no store {ticket.store_id}.")
        ticket = ticket.model_copy(update={"store_name": store.store_name})
    elif identity.role == Role.STORE_MANAGER:
        ticket = ticket.model_copy(update={"store_id": identity.store_id})
    return TicketCreated(ticket_id=await platform.create_ticket(ticket))


@router.get("/samples", response_model=dict[str, list[SampleTicket]])
async def samples(identity: IdentityDep, platform: PlatformDep) -> dict[str, list[SampleTicket]]:
    async with get_sessionmaker()() as session:
        query = select(TicketRow).where(TicketRow.source == "sample")
        if identity.role == Role.STORE_MANAGER:
            query = query.where(TicketRow.store_id == identity.store_id)
        rows = list(await session.scalars(query.order_by(TicketRow.ticket_id)))
    groups: dict[str, list[SampleTicket]] = {}
    for row in rows:
        ticket = Ticket(
            ticket_id=row.ticket_id,
            store_id=row.store_id,
            category=row.category,
            subcategory=row.subcategory,
            tags=list(row.tags or []),
        )
        kind = sample_kind(ticket)
        groups.setdefault(kind, []).append(
            SampleTicket(
                ticket_id=row.ticket_id,
                store_id=row.store_id,
                subject=row.subject,
                category=row.category,
                subcategory=row.subcategory,
                kind=kind,
                description=row.description,
                asset_id=row.asset_id,
                submitted_by=row.submitted_by,
                contact_phone=row.contact_phone,
            )
        )
    return groups


@router.post("/tickets/{ticket_id}/runs", response_model=RunStarted, status_code=status.HTTP_202_ACCEPTED)
async def start_run(
    ticket_id: str, body: RunStart, identity: IdentityDep, platform: PlatformDep, runner: RunnerDep
) -> RunStarted:
    ticket = await platform.get_ticket(ticket_id)
    if ticket is None:
        raise NotFoundError(f"There is no ticket {ticket_id}.")
    identity.require_store(ticket.store_id)
    mode = RunMode(body.mode)
    purpose = "test" if mode == RunMode.ONE_PASS else "demo"
    run_id = await runner.create_run(ticket_id, mode, body.hide_history, purpose)
    runner.start(run_id, runner.initial_state(run_id, ticket_id, mode, body.hide_history, purpose))
    return RunStarted(run_id=run_id, ticket_id=ticket_id)
