"""A run as the screens see it.

The store manager gets plain progress words, the assistant's messages and the current screen; L1 and the
reviewer get the full case record. An answer for a screen that is no longer current gets a 409.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from agent_suite.api.deps import Identity, IdentityDep, PlatformDep, RunnerDep
from agent_suite.api.schemas.runs import Accepted, MessageAuthor, RunView, ScreenView, StoreMessage
from agent_suite.db.models import RunRow, RunStepRow, ScreenRow, TicketEventRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.exceptions import AccessDeniedError, NotFoundError, StaleAnswerError
from agent_suite.domain.models import Role
from agent_suite.engine.case_record import case_record, store_progress
from agent_suite.engine.events import step_event
from agent_suite.engine.screens import Answer
from agent_suite.services.platform.client import PlatformClient

router = APIRouter(tags=["runs"])
HEARTBEAT_SECONDS = 15.0
# Who may write to the store, as the ticket events name them, and how the store page names them.
MESSAGE_AUTHORS: dict[str, MessageAuthor] = {"AI Assistant": "assistant", "L1 Agent": "l1", "L2 Engineer": "l2"}


async def load_run(run_id: str, identity: Identity, platform: PlatformClient) -> RunRow:
    async with get_sessionmaker()() as session:
        row = await session.get(RunRow, run_id)
    if row is None:
        raise NotFoundError(f"There is no run {run_id}.")
    ticket = await platform.get_ticket(row.ticket_id)
    if ticket is None:
        raise NotFoundError(f"There is no ticket {row.ticket_id}.")
    identity.require_store(ticket.store_id)
    return row


async def steps_of(run_id: str) -> list[RunStepRow]:
    async with get_sessionmaker()() as session:
        return list(
            await session.scalars(select(RunStepRow).where(RunStepRow.run_id == run_id).order_by(RunStepRow.seq))
        )


async def store_messages(ticket_id: str, since: datetime) -> list[StoreMessage]:
    """The messages to the store from this run onward, oldest first, each with its author. Earlier runs on the
    same ticket are not shown."""
    async with get_sessionmaker()() as session:
        rows = await session.execute(
            select(TicketEventRow.actor, TicketEventRow.note)
            .where(TicketEventRow.ticket_id == ticket_id, TicketEventRow.kind == "comment")
            .where(TicketEventRow.timestamp >= since)
            .where(TicketEventRow.actor.in_(list(MESSAGE_AUTHORS)))
            .order_by(TicketEventRow.timestamp, TicketEventRow.id)
        )
        return [StoreMessage(author=MESSAGE_AUTHORS[actor], text=note) for actor, note in rows if note]


def numbers(row: RunRow) -> dict[str, Any]:
    return {
        "cost_usd": round(row.total_cost_usd, 5),
        "agent_seconds": round(row.agent_working_ms / 1000, 1),
        "first_question_seconds": round(row.first_question_working_ms / 1000, 1)
        if row.first_question_working_ms is not None
        else None,
        "first_reply_seconds": round(row.first_reply_working_ms / 1000, 1)
        if row.first_reply_working_ms is not None
        else None,
        "human_wait_seconds": round(row.human_wait_ms / 1000, 1),
        "tokens": {
            "input": row.input_tokens,
            "output": row.output_tokens,
            "cache_read": row.cache_read_tokens,
            "cache_write": row.cache_write_tokens,
        },
    }


@router.get("/runs/{run_id}", response_model=RunView)
async def get_run(run_id: str, identity: IdentityDep, platform: PlatformDep, runner: RunnerDep) -> RunView:
    row = await load_run(run_id, identity, platform)
    view = RunView(
        run_id=row.run_id,
        ticket_id=row.ticket_id,
        status=row.status,
        mode=row.mode,
        purpose=row.purpose,
        llm_mode=row.llm_mode,
        replayed=row.replayed,
        retry_state=row.retry_state or {},
        outcome=row.outcome or {},
        l1_acted=row.l1_acted,
        progress=store_progress([s.step for s in await steps_of(run_id) if s.status == "done"]),
        store_messages=await store_messages(row.ticket_id, row.started_at),
    )
    if identity.role == Role.STORE_MANAGER:
        return view
    state = await runner.state(run_id)
    if state is not None:
        view.case = case_record(state)
        view.checks = [line.model_dump() for line in state.checks.lines]
    if identity.role == Role.REVIEWER:
        view.numbers = numbers(row)
    return view


@router.get("/runs/{run_id}/steps", response_model=list[dict[str, Any]])
async def get_steps(run_id: str, identity: IdentityDep, platform: PlatformDep) -> list[dict[str, Any]]:
    await load_run(run_id, identity, platform)
    if identity.role == Role.STORE_MANAGER:
        raise AccessDeniedError("The timeline is for L1 and the reviewer.")
    rows = await steps_of(run_id)
    show_costs = identity.role == Role.REVIEWER
    result = []
    for row in rows:
        event = step_event(row) | {"detail": row.detail or {}}
        if not show_costs:
            event.pop("cost_usd", None)
        result.append(event)
    return result


@router.get("/runs/{run_id}/events")
async def stream_events(
    run_id: str, request: Request, identity: IdentityDep, platform: PlatformDep, runner: RunnerDep
) -> StreamingResponse:
    """New steps, screens and retry notices as server-sent events. A dropped stream reconnects and reloads."""
    await load_run(run_id, identity, platform)
    queue = runner.bus.subscribe(run_id)

    async def events() -> AsyncIterator[str]:
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                except TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                if identity.role == Role.STORE_MANAGER:
                    event = {
                        k: v
                        for k, v in event.items()
                        if k
                        in {
                            "type",
                            "run_id",
                            "step",
                            "status",
                            "kind",
                            "next_attempt",
                            "of_attempts",
                            "next_attempt_at",
                        }
                    }
                elif identity.role != Role.REVIEWER:
                    event.pop("cost_usd", None)
                yield f"data: {json.dumps(event, default=str)}\n\n"
        finally:
            runner.bus.unsubscribe(run_id, queue)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.get("/runs/{run_id}/screen", response_model=ScreenView)
async def get_screen(run_id: str, identity: IdentityDep, platform: PlatformDep, runner: RunnerDep) -> ScreenView:
    row = await load_run(run_id, identity, platform)
    screen: ScreenRow | None = await runner.current_screen(run_id, audience="store")
    return ScreenView(run_status=row.status, screen=screen.payload if screen else None)


@router.post("/runs/{run_id}/answer", response_model=Accepted, status_code=status.HTTP_202_ACCEPTED)
async def answer(
    run_id: str, body: Answer, identity: IdentityDep, platform: PlatformDep, runner: RunnerDep
) -> Accepted:
    await load_run(run_id, identity, platform)
    identity.require(Role.STORE_MANAGER, Role.REVIEWER)
    screen = await runner.current_screen(run_id, audience="store")
    if screen is None or screen.screen_id != body.screen_id:
        raise StaleAnswerError("This screen was already answered or is no longer current.")
    await runner.answer(run_id, body.model_copy(update={"actor": "Store Manager"}))
    return Accepted()


@router.post("/runs/{run_id}/retry", response_model=Accepted, status_code=status.HTTP_202_ACCEPTED)
async def retry(run_id: str, identity: IdentityDep, platform: PlatformDep, runner: RunnerDep) -> Accepted:
    await load_run(run_id, identity, platform)
    await runner.retry(run_id)
    return Accepted()


@router.post("/runs/{run_id}/send-to-l1", response_model=Accepted, status_code=status.HTTP_202_ACCEPTED)
async def send_to_l1(run_id: str, identity: IdentityDep, platform: PlatformDep, runner: RunnerDep) -> Accepted:
    await load_run(run_id, identity, platform)
    await runner.send_to_l1(run_id)
    return Accepted()
