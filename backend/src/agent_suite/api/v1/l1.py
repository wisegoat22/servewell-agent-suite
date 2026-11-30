"""L1's queue and actions, L2's queue and report. Every action works without
the model, and each names the wait it answers; an action for a wait that is no longer current gets a 409."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, status
from sqlalchemy import select, true
from sqlalchemy.orm import aliased
from sqlalchemy.sql.selectable import LateralFromClause

from agent_suite.api.deps import IdentityDep, PlatformDep, RunnerDep
from agent_suite.api.schemas.l1 import ChecklistItem, HandoffEdit, L1Action, L2Report, QueueItem, QueueView, TicketView
from agent_suite.api.schemas.runs import Accepted
from agent_suite.db.models import HandoffRow, RunRow, RunStepRow, ScreenRow, TicketEventRow, TicketRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.exceptions import NotFoundError, StaleAnswerError
from agent_suite.domain.models import Handoff, Role
from agent_suite.engine.case_record import case_record
from agent_suite.engine.events import step_event
from agent_suite.engine.handoff import FIELD_LABELS
from agent_suite.engine.runner import WorkflowRunner
from agent_suite.engine.screens import Answer

router = APIRouter(tags=["l1 and l2"])

GROUPS = ("waiting_closure", "handed_over", "drafts_untested", "escalated", "assistant_unavailable")
ACTIONS = {
    "confirm-closure": "confirm_closure",
    "reopen": "reopen",
    "resolve": "resolve",
    "escalate": "escalate",
    "route-out": "route_out",
}
QUEUE_STATUSES = ("with_l1", "waiting_closure", "escalated")


async def latest_run(ticket_id: str) -> RunRow | None:
    async with get_sessionmaker()() as session:
        return await session.scalar(
            select(RunRow).where(RunRow.ticket_id == ticket_id).order_by(RunRow.started_at.desc()).limit(1)
        )


async def latest_handover(ticket_id: str) -> TicketEventRow | None:
    async with get_sessionmaker()() as session:
        return await session.scalar(
            select(TicketEventRow)
            .where(TicketEventRow.ticket_id == ticket_id, TicketEventRow.kind == "handover")
            .order_by(TicketEventRow.timestamp.desc(), TicketEventRow.id.desc())
            .limit(1)
        )


def newest_run() -> LateralFromClause:
    """The newest run of the ticket on the same row. A part of the queue queries, so that a queue is one query
    however many tickets it holds."""
    return (
        select(RunRow.run_id, RunRow.status, RunRow.l1_acted)
        .where(RunRow.ticket_id == TicketRow.ticket_id)
        .order_by(RunRow.started_at.desc())
        .limit(1)
        .lateral("newest_run")
    )


def newest_handover() -> LateralFromClause:
    return (
        select(TicketEventRow.data, TicketEventRow.timestamp)
        .where(TicketEventRow.ticket_id == TicketRow.ticket_id, TicketEventRow.kind == "handover")
        .order_by(TicketEventRow.timestamp.desc(), TicketEventRow.id.desc())
        .limit(1)
        .lateral("newest_handover")
    )


def group_of(ticket_status: str, run_status: str | None, l1_acted: bool | None, handover: dict[str, Any]) -> str:
    if run_status in {"assistant_unavailable", "failed"}:
        return "assistant_unavailable"
    if ticket_status == "escalated":
        return "escalated"
    if ticket_status == "waiting_closure":
        return "waiting_closure"
    if handover.get("assistant_unavailable") and not l1_acted:
        return "assistant_unavailable"
    if handover.get("draft_only"):
        return "drafts_untested"
    return "handed_over"


async def open_wait(run_id: str, audience: str) -> ScreenRow | None:
    async with get_sessionmaker()() as session:
        return await session.scalar(
            select(ScreenRow).where(
                ScreenRow.run_id == run_id, ScreenRow.status == "open", ScreenRow.audience == audience
            )
        )


async def answer_wait(runner: WorkflowRunner, ticket_id: str, audience: str, answer: Answer) -> None:
    run = await latest_run(ticket_id)
    wait = await open_wait(run.run_id, audience) if run else None
    if run is None or wait is None or wait.screen_id != answer.screen_id:
        raise StaleAnswerError("This ticket is not waiting for that action any more. Reload the ticket.")
    await runner.answer(run.run_id, answer)


@router.get("/l1/queue", response_model=QueueView)
async def l1_queue(identity: IdentityDep, runner: RunnerDep) -> QueueView:
    identity.require(Role.L1, Role.REVIEWER)
    run, handover = newest_run(), newest_handover()
    query = (
        select(
            TicketRow.ticket_id,
            TicketRow.store_id,
            TicketRow.subject,
            TicketRow.status,
            TicketRow.priority,
            TicketRow.created_at,
            run.c.run_id,
            run.c.status.label("run_status"),
            run.c.l1_acted,
            handover.c.data.label("handover"),
            handover.c.timestamp.label("handed_over_at"),
        )
        .select_from(TicketRow)
        .outerjoin(run, true())
        .outerjoin(handover, true())
        .where(TicketRow.status.in_(QUEUE_STATUSES))
        .order_by(TicketRow.ticket_id)
    )
    async with get_sessionmaker()() as session:
        rows = (await session.execute(query)).all()
    groups: dict[str, list[QueueItem]] = {name: [] for name in GROUPS}
    for row in rows:
        data: dict[str, Any] = row.handover or {}
        groups[group_of(row.status, row.run_status, row.l1_acted, data)].append(
            QueueItem(
                ticket_id=row.ticket_id,
                store_id=row.store_id,
                subject=row.subject,
                status=row.status,
                priority=str(data.get("priority") or row.priority),
                run_id=row.run_id or "",
                recommendation=str(data.get("recommendation", "none")),
                urgent=bool(data.get("urgent")),
                updated_at=(row.handed_over_at or row.created_at).isoformat(),
            )
        )
    return QueueView(groups=groups, assistant=runner.gateway.health())


@router.get("/l1/tickets/{ticket_id}", response_model=TicketView)
async def l1_ticket(ticket_id: str, identity: IdentityDep, platform: PlatformDep, runner: RunnerDep) -> TicketView:
    identity.require(Role.L1, Role.REVIEWER)
    ticket = await platform.get_ticket(ticket_id)
    if ticket is None:
        raise NotFoundError(f"There is no ticket {ticket_id}.")
    run = await latest_run(ticket_id)
    state = await runner.state(run.run_id) if run else None
    async with get_sessionmaker()() as session:
        handoff = await session.scalar(
            select(HandoffRow).where(HandoffRow.ticket_id == ticket_id).order_by(HandoffRow.id.desc()).limit(1)
        )
        steps = (
            list(
                await session.scalars(
                    select(RunStepRow).where(RunStepRow.run_id == run.run_id).order_by(RunStepRow.seq)
                )
            )
            if run
            else []
        )
        events = list(
            await session.scalars(
                select(TicketEventRow).where(TicketEventRow.ticket_id == ticket_id).order_by(TicketEventRow.timestamp)
            )
        )
    wait = await open_wait(run.run_id, "l1") if run else None
    handover = await latest_handover(ticket_id)
    timeline = []
    for step in steps:
        item = step_event(step)
        item.pop("cost_usd", None)
        timeline.append(item)
    handoff_view: dict[str, Any] | None = None
    if handoff is not None:
        handoff_view = {
            "asset_id": handoff.asset_id,
            "error_text": handoff.error_text,
            "steps_tried": handoff.steps_tried,
            "store_impact": handoff.store_impact,
            "summary": handoff.summary,
            "recommendation": handoff.recommendation,
            "complete": handoff.complete,
            "missing_fields": handoff.missing_fields,
            "check_state": handoff.check_state,
            "changed_by_l1": handoff.changed_by_l1,
        }
    return TicketView(
        ticket=ticket.model_dump(mode="json") | {"status": (await ticket_status(ticket_id))},
        run={"run_id": run.run_id, "status": run.status, "l1_acted": run.l1_acted, "llm_mode": run.llm_mode}
        if run
        else None,
        case=case_record(state) if state else None,
        checks=[line.model_dump() for line in state.checks.lines] if state else [],
        handoff=handoff_view,
        wait={"wait_id": wait.screen_id, "buttons": wait.payload.get("buttons", []), "title": wait.payload.get("title")}
        if wait
        else None,
        handover=handover.data if handover else {},
        timeline=timeline,
        events=[
            {"timestamp": e.timestamp.isoformat(), "actor": e.actor, "kind": e.kind, "note": e.note} for e in events
        ],
        assistant=runner.gateway.health(),
    )


async def ticket_status(ticket_id: str) -> str:
    async with get_sessionmaker()() as session:
        row = await session.get(TicketRow, ticket_id)
        return row.status if row else ""


@router.post("/l1/tickets/{ticket_id}/checklist", response_model=Accepted)
async def checklist(ticket_id: str, body: ChecklistItem, identity: IdentityDep) -> Accepted:
    identity.require(Role.L1)
    async with get_sessionmaker()() as session:
        if await session.get(TicketRow, ticket_id) is None:
            raise NotFoundError(f"There is no ticket {ticket_id}.")
        mark = "done" if body.done else "not done"
        session.add(
            TicketEventRow(
                ticket_id=ticket_id, actor="L1 Agent", kind="status_change", note=f"Checklist: {body.item} ({mark})"
            )
        )
        await session.commit()
    return Accepted()


@router.post("/l1/tickets/{ticket_id}/handoff", response_model=Accepted)
async def edit_handoff(ticket_id: str, body: HandoffEdit, identity: IdentityDep, platform: PlatformDep) -> Accepted:
    """L1 changes the handoff before escalating; the change is recorded."""
    identity.require(Role.L1)
    run = await latest_run(ticket_id)
    filled = {
        "asset_id": bool(body.asset_id.strip()),
        "error_text": bool(body.error_text.strip()),
        "steps_tried": bool(body.steps_tried),
        "store_impact": bool(body.store_impact.strip()),
    }
    missing = [FIELD_LABELS[name] for name, ok in filled.items() if not ok]
    handoff = Handoff(**body.model_dump(), complete=not missing, missing_fields=missing)
    await platform.save_l1_handoff(ticket_id, run.run_id if run else "", handoff)
    return Accepted()


@router.post("/l1/tickets/{ticket_id}/{action}", response_model=Accepted, status_code=status.HTTP_202_ACCEPTED)
async def l1_action(ticket_id: str, action: str, body: L1Action, identity: IdentityDep, runner: RunnerDep) -> Accepted:
    identity.require(Role.L1)
    if action not in ACTIONS:
        raise NotFoundError(f"There is no L1 action {action}.")
    answer = Answer(screen_id=body.wait_id, action=ACTIONS[action], note=body.note, actor="L1 Agent")
    await answer_wait(runner, ticket_id, "l1", answer)
    return Accepted()


@router.get("/l2/queue", response_model=list[dict[str, Any]])
async def l2_queue(identity: IdentityDep) -> list[dict[str, Any]]:
    identity.require(Role.L2, Role.REVIEWER)
    run = newest_run()
    wait = (
        select(ScreenRow.screen_id)
        .where(ScreenRow.run_id == run.c.run_id, ScreenRow.status == "open", ScreenRow.audience == "l2")
        .limit(1)
        .lateral("open_wait")
    )
    newest_handoff = (
        select(HandoffRow)
        .where(HandoffRow.ticket_id == TicketRow.ticket_id)
        .order_by(HandoffRow.id.desc())
        .limit(1)
        .lateral("newest_handoff")
    )
    sent = aliased(HandoffRow, newest_handoff)
    query = (
        select(TicketRow.ticket_id, TicketRow.store_id, TicketRow.subject, wait.c.screen_id, sent)
        .select_from(TicketRow)
        .outerjoin(run, true())
        .outerjoin(wait, true())
        .outerjoin(sent, true())
        .where(TicketRow.status == "escalated")
        .order_by(TicketRow.ticket_id)
    )
    async with get_sessionmaker()() as session:
        rows = (await session.execute(query)).all()
    items = []
    for ticket_id, store_id, subject, wait_id, handoff in rows:
        items.append(
            {
                "ticket_id": ticket_id,
                "store_id": store_id,
                "subject": subject,
                "wait_id": wait_id or "",
                "handoff": None
                if handoff is None
                else {
                    "asset_id": handoff.asset_id,
                    "error_text": handoff.error_text,
                    "steps_tried": handoff.steps_tried,
                    "store_impact": handoff.store_impact,
                    "summary": handoff.summary,
                    "recommendation": handoff.recommendation,
                    "complete": handoff.complete,
                    "missing_fields": handoff.missing_fields,
                },
            }
        )
    return items


@router.post("/l2/tickets/{ticket_id}/report", response_model=Accepted, status_code=status.HTTP_202_ACCEPTED)
async def l2_report(ticket_id: str, body: L2Report, identity: IdentityDep, runner: RunnerDep) -> Accepted:
    identity.require(Role.L2)
    answer = Answer(
        screen_id=body.wait_id, action="l2_report", note=body.note, actor="L2 Engineer", data={"outcome": body.outcome}
    )
    await answer_wait(runner, ticket_id, "l2", answer)
    return Accepted()
