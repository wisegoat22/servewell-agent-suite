"""Basic recording: every step goes into run_steps with its time, tokens and cost, and is pushed to the
browser as a server-sent event. There is no trace viewer and no outside tracing service."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_suite.core.clock import Clock
from agent_suite.core.security import mask_contacts
from agent_suite.db.models import RunStepRow
from agent_suite.services.llm_gateway import StepMeter

GROUP_COMPLETE = "Complete the ticket"
GROUP_DECIDE = "Work out what to do"
GROUP_STORE = "Do it with the store"
GROUP_END = "The end"

TIMELINE_GROUPS: dict[str, str] = {
    "receive": GROUP_COMPLETE,
    "lookups": GROUP_COMPLETE,
    "understand": GROUP_COMPLETE,
    "ask": GROUP_COMPLETE,
    "completeness": GROUP_COMPLETE,
    "diagnose": GROUP_DECIDE,
    "decide": GROUP_DECIDE,
    "validate": GROUP_DECIDE,
    "write": GROUP_DECIDE,
    "check": GROUP_DECIDE,
    "act": GROUP_STORE,
    "guided": GROUP_STORE,
    "automation": GROUP_STORE,
    "approval": GROUP_STORE,
    "closing_write": GROUP_END,
    "closing_check": GROUP_END,
    "handover": GROUP_END,
    "failure": GROUP_END,
    "l1": GROUP_END,
    "l2": GROUP_END,
    "close": GROUP_END,
}


class EventBus:
    """In-process publish and subscribe for the timeline's server-sent events."""

    def __init__(self) -> None:
        self._queues: dict[str, list[asyncio.Queue[dict[str, Any]]]] = defaultdict(list)

    def subscribe(self, run_id: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        self._queues[run_id].append(queue)
        return queue

    def unsubscribe(self, run_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        if queue in self._queues.get(run_id, []):
            self._queues[run_id].remove(queue)

    def publish(self, run_id: str, event: dict[str, Any]) -> None:
        for queue in list(self._queues.get(run_id, [])):
            if not queue.full():
                queue.put_nowait(event)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def step_event(row: RunStepRow) -> dict[str, Any]:
    return {
        "type": "step",
        "run_id": row.run_id,
        "seq": row.seq,
        "step": row.step,
        "group": row.timeline_group,
        "status": row.status,
        "summary": row.summary,
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "duration_ms": row.duration_ms,
        "cost_usd": round(row.cost_usd, 5),
    }


class StepRecorder:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], bus: EventBus, clock: Clock) -> None:
        self._sessionmaker = sessionmaker
        self.bus = bus
        self.clock = clock

    async def _next_seq(self, session: AsyncSession, run_id: str) -> int:
        current = await session.scalar(select(func.max(RunStepRow.seq)).where(RunStepRow.run_id == run_id))
        return int(current or 0) + 1

    async def start(self, run_id: str, step: str, summary: str = "") -> int:
        async with self._sessionmaker() as session:
            seq = await self._next_seq(session, run_id)
            row = RunStepRow(
                run_id=run_id,
                seq=seq,
                step=step,
                timeline_group=TIMELINE_GROUPS.get(step, GROUP_END),
                status="running",
                started_at=self.clock.now(),
                summary=mask_contacts(summary),
                detail={},
            )
            session.add(row)
            await session.commit()
            self.bus.publish(run_id, step_event(row))
            return seq

    async def finish(
        self,
        run_id: str,
        seq: int,
        *,
        status: str,
        summary: str,
        detail: dict[str, Any] | None = None,
        meter: StepMeter | None = None,
        error_class: str | None = None,
        error_message: str | None = None,
    ) -> None:
        async with self._sessionmaker() as session:
            row = await session.scalar(select(RunStepRow).where(RunStepRow.run_id == run_id, RunStepRow.seq == seq))
            if row is None:
                return
            now = self.clock.now()
            row.status = status
            row.finished_at = now
            row.duration_ms = int((now - row.started_at).total_seconds() * 1000)
            row.summary = mask_contacts(summary)
            payload = dict(detail or {})
            if meter is not None:
                row.attempts = meter.attempts
                row.input_tokens = meter.usage.input_tokens
                row.output_tokens = meter.usage.output_tokens
                row.cache_read_tokens = meter.usage.cache_read_tokens
                row.cache_write_tokens = meter.usage.cache_write_tokens
                row.cost_usd = meter.cost_usd
                if meter.notes:
                    payload["notes"] = meter.notes
                if meter.fallback_models:
                    payload["fallback_models"] = meter.fallback_models
            row.detail = payload
            row.error_class = error_class
            row.error_message = mask_contacts(error_message) if error_message else None
            await session.commit()
            self.bus.publish(run_id, step_event(row))

    async def fail_unfinished(self, run_id: str, summary: str) -> int:
        """Mark the steps that were still running as failed, for example after a service restart."""
        async with self._sessionmaker() as session:
            rows = list(
                await session.scalars(
                    select(RunStepRow).where(RunStepRow.run_id == run_id, RunStepRow.status == "running")
                )
            )
            now = self.clock.now()
            for row in rows:
                row.status = "failed"
                row.finished_at = now
                row.duration_ms = int((now - row.started_at).total_seconds() * 1000)
                row.summary = summary
                row.error_class = "service_restart"
            await session.commit()
        for row in rows:
            self.bus.publish(run_id, step_event(row))
        return len(rows)

    async def add(
        self, run_id: str, step: str, *, status: str, summary: str, detail: dict[str, Any] | None = None
    ) -> int:
        """Record a step that has no duration of its own, such as a wait starting."""
        seq = await self.start(run_id, step, summary)
        await self.finish(run_id, seq, status=status, summary=summary, detail=detail)
        return seq

    async def mark(self, run_id: str, seq: int, status: str, summary: str) -> None:
        async with self._sessionmaker() as session:
            now = self.clock.now()
            row = await session.scalar(select(RunStepRow).where(RunStepRow.run_id == run_id, RunStepRow.seq == seq))
            if row is None:
                return
            await session.execute(
                update(RunStepRow)
                .where(RunStepRow.id == row.id)
                .values(
                    status=status,
                    summary=summary,
                    finished_at=now,
                    duration_ms=int((now - row.started_at).total_seconds() * 1000),
                )
            )
            await session.commit()
            row.status, row.summary = status, summary
            self.bus.publish(run_id, step_event(row))
