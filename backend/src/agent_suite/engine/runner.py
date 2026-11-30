"""Runs the workflow: starts runs, turns each pause into a stored screen, and resumes with an answer.

Every wait uses one mechanism: LangGraph's interrupt() with the state saved in Postgres, and the run id as the
thread id (the same sample ticket is run many times). An answer for a screen that is no longer current is
refused, so a double click or a stale tab cannot move a run twice. A background task resumes screens whose
time has run out with the action expired.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_suite.config import Settings
from agent_suite.core.clock import Clock
from agent_suite.core.step_config import StepConfig
from agent_suite.db.models import KbDocumentRow, RunRow, ScreenRow
from agent_suite.domain.exceptions import NotFoundError, StaleAnswerError
from agent_suite.domain.models import RunMode, RunStatus, StepError
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.events import EventBus, StepRecorder
from agent_suite.engine.graph import RETRYABLE, build_graph
from agent_suite.engine.screens import Answer, ScreenPayload, validate_answer
from agent_suite.engine.state import WorkflowState, state_models
from agent_suite.services.llm_gateway import LlmGateway, RetryNotice
from agent_suite.services.platform.client import PlatformClient

log = logging.getLogger(__name__)

STATUS_FOR_SCREEN = {
    "question": RunStatus.WAITING_STORE,
    "steps": RunStatus.WAITING_STORE,
    "no_runbook": RunStatus.WAITING_STORE,
    "unavailable": RunStatus.WAITING_STORE,
    "approval": RunStatus.WAITING_APPROVAL,
    "l1_wait": RunStatus.WAITING_L1,
    "waiting_l1": RunStatus.WAITING_L1,
    "l2_wait": RunStatus.WAITING_L2,
}


WHO_WAITS = {"store": "store manager", "l1": "L1 person", "l2": "L2 engineer"}


def conninfo(database_url: str) -> str:
    return database_url.replace("postgresql+psycopg://", "postgresql://")


@asynccontextmanager
async def open_checkpointer(database_url: str) -> Any:
    """The Postgres checkpointer, with an explicit list of the classes it may rebuild from a saved state."""
    pool = AsyncConnectionPool(
        conninfo(database_url),
        open=False,
        max_size=10,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open()
    try:
        serde = JsonPlusSerializer(allowed_msgpack_modules=state_models())
        saver = AsyncPostgresSaver(pool, serde=serde)  # type: ignore[arg-type]
        await saver.setup()
        yield saver
    finally:
        await pool.close()


# The step name the timeline uses for a node, where the two differ.
RESTART_STEP_NAMES = {"understand_turn": "understand", "understand_tools": "understand"}


class WorkflowRunner:
    def __init__(
        self,
        *,
        checkpointer: Any,
        platform: PlatformClient,
        gateway: LlmGateway,
        sessionmaker: async_sessionmaker[AsyncSession],
        clock: Clock,
        bus: EventBus,
        config: StepConfig,
        settings: Settings,
    ) -> None:
        self.graph = build_graph(checkpointer)
        self.platform = platform
        self.gateway = gateway
        self.sessionmaker = sessionmaker
        self.clock = clock
        self.bus = bus
        self.recorder = StepRecorder(sessionmaker, bus, clock)
        self.config = config
        self.settings = settings
        self._semaphore = asyncio.Semaphore(settings.max_concurrent_runs)
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._cancel: dict[str, asyncio.Event] = {}
        self._sweeper: asyncio.Task[None] | None = None

    # --- creating and starting runs ---

    async def version_stamp(self) -> dict[str, Any]:
        async with self.sessionmaker() as session:
            indexed = await session.scalar(select(func.max(KbDocumentRow.indexed_at)))
        return {
            "steps": {
                name: {"model": s.model, "effort": s.effort, "prompt": s.prompt_version}
                for name, s in self.config.steps.items()
            },
            "config_hash": self.config.config_hash,
            "code_version": self.settings.code_version,
            "knowledge_index_date": indexed.isoformat() if indexed else None,
        }

    async def create_run(self, ticket_id: str, mode: RunMode, hide_history: bool, purpose: str) -> str:
        run_id = f"RUN-{uuid.uuid4().hex[:12]}"
        stamp = await self.version_stamp()
        async with self.sessionmaker() as session:
            session.add(
                RunRow(
                    run_id=run_id,
                    ticket_id=ticket_id,
                    mode=mode.value,
                    status=RunStatus.RUNNING.value,
                    purpose=purpose,
                    thread_id=run_id,
                    hide_history=hide_history,
                    llm_mode=self.gateway.mode,
                    started_at=self.clock.now(),
                    version_stamp=stamp,
                )
            )
            await session.commit()
        return run_id

    def initial_state(
        self, run_id: str, ticket_id: str, mode: RunMode, hide_history: bool, purpose: str
    ) -> WorkflowState:
        return WorkflowState(run_id=run_id, ticket_id=ticket_id, mode=mode, hide_history=hide_history, purpose=purpose)

    def start(self, run_id: str, state: WorkflowState) -> None:
        self._spawn(run_id, state)

    async def run_to_end(self, run_id: str, state: WorkflowState) -> None:
        """Run in the foreground until the run pauses or ends. Used by one-pass runs and tests."""
        await self._advance(run_id, state)

    def _spawn(self, run_id: str, payload: WorkflowState | Command[Any] | None) -> None:
        task = asyncio.create_task(self._advance(run_id, payload), name=f"run-{run_id}")
        self._tasks[run_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(run_id, None))

    async def wait_idle(self, run_id: str) -> None:
        task = self._tasks.get(run_id)
        if task is not None:
            await asyncio.shield(task)

    # --- one stretch of a run ---

    def _deps(self, run_id: str, purpose: str) -> RunDeps:
        cancel = self._cancel.setdefault(run_id, asyncio.Event())

        async def on_retry_wait(notice: RetryNotice | None) -> None:
            await self._retry_state(run_id, notice)

        return RunDeps(
            platform=self.platform,
            gateway=self.gateway,
            sessionmaker=self.sessionmaker,
            clock=self.clock,
            recorder=self.recorder,
            config=self.config,
            settings=self.settings,
            stretch_started=self.clock.monotonic(),
            purpose=purpose,
            cancel_event=cancel,
            on_retry_wait=on_retry_wait,
        )

    async def _advance(self, run_id: str, payload: WorkflowState | Command[Any] | None) -> None:
        async with self._semaphore:
            row = await self._run_row(run_id)
            deps = self._deps(run_id, row.purpose)
            started = self.clock.monotonic()
            await self._set_run(run_id, status=RunStatus.RUNNING.value)
            try:
                result = await self.graph.ainvoke(
                    payload, {"configurable": {"thread_id": run_id}}, context=deps, durability="sync"
                )
            except Exception as exc:  # a crash outside every node: the run is shown to L1 as failed
                log.exception("Run %s stopped outside a node", run_id)
                await self._set_run(run_id, status=RunStatus.FAILED.value, failed_step=f"runner: {type(exc).__name__}")
                self.bus.publish(run_id, {"type": "run", "run_id": run_id, "status": RunStatus.FAILED.value})
                return
            finally:
                await self._add_working_time(run_id, self.clock.monotonic() - started)
            await self._after(run_id, result)

    async def _after(self, run_id: str, result: Any) -> None:
        interrupts = result.get("__interrupt__") if isinstance(result, dict) else None
        if interrupts:
            screen = ScreenPayload.model_validate(interrupts[0].value)
            await self._open_screen(screen)
            return
        state = WorkflowState.model_validate({k: v for k, v in result.items() if k != "__interrupt__"})
        status = RunStatus.COMPLETED
        if state.errors and state.route == "failure":
            kinds = {e.error_class for e in state.errors}
            status = RunStatus.FAILED if kinds == {"failed"} else RunStatus.ASSISTANT_UNAVAILABLE
        outcome = state.outcome.model_dump() if state.outcome else {}
        await self._set_run(
            run_id,
            status=status.value,
            finished_at=self.clock.now(),
            outcome=outcome,
            failed_step=state.failed_step or None,
        )
        self.bus.publish(run_id, {"type": "run", "run_id": run_id, "status": status.value})

    async def _open_screen(self, screen: ScreenPayload) -> None:
        """Store the screen a run now waits on. A wait can open a second screen for another audience (the
        failure wait shows the store's screen and L1's at once); answering either closes both."""
        companion = screen.extra.get("companion")
        screens = [screen] + ([ScreenPayload.model_validate(companion)] if companion else [])
        async with self.sessionmaker() as session:
            await session.execute(
                update(ScreenRow)
                .where(ScreenRow.run_id == screen.run_id, ScreenRow.status == "open")
                .values(status="superseded")
            )
            for item in screens:
                expires = datetime.fromisoformat(item.expires_at) if item.expires_at else None
                if await session.get(ScreenRow, item.screen_id) is None:
                    session.add(
                        ScreenRow(
                            screen_id=item.screen_id,
                            run_id=item.run_id,
                            audience=item.audience,
                            kind=item.kind,
                            payload=item.model_dump(mode="json"),
                            status="open",
                            created_at=self.clock.now(),
                            expires_at=expires,
                        )
                    )
            run = await session.get(RunRow, screen.run_id)
            if run is not None:
                status = screen.extra.get("run_status") or STATUS_FOR_SCREEN.get(screen.kind, RunStatus.WAITING_STORE)
                run.status = RunStatus(status).value
                if screen.kind == "question" and run.first_question_at is None:
                    run.first_question_at = self.clock.now()
                    run.first_question_working_ms = run.agent_working_ms
            await session.commit()
        await self.recorder.add(
            screen.run_id,
            {"question": "ask", "l1_wait": "l1", "l2_wait": "l2", "unavailable": "failure"}.get(screen.kind, "act"),
            status="waiting",
            summary=f"Waiting for the {WHO_WAITS.get(screen.audience, screen.audience)}: {screen.title}",
            detail={"screen_id": screen.screen_id, "kind": screen.kind},
        )
        self.bus.publish(
            screen.run_id,
            {"type": "screen", "run_id": screen.run_id, "screen_id": screen.screen_id, "kind": screen.kind},
        )

    async def current_screen(self, run_id: str, audience: str | None = None) -> ScreenRow | None:
        async with self.sessionmaker() as session:
            query = select(ScreenRow).where(ScreenRow.run_id == run_id, ScreenRow.status == "open")
            if audience:
                query = query.where(ScreenRow.audience == audience)
            return await session.scalar(query.order_by(ScreenRow.created_at.desc()).limit(1))

    async def answer(self, run_id: str, answer: Answer, *, wait: bool = False) -> None:
        """Resume a waiting run. Refused with a 409 when the screen is not the run's current open screen."""
        async with self.sessionmaker() as session:
            # The row is locked until the commit, so of two answers at the same moment the second waits here and then
            # finds the screen answered.
            screen_row = await session.get(ScreenRow, answer.screen_id, with_for_update=True)
            if screen_row is None or screen_row.run_id != run_id:
                raise NotFoundError("No such screen for this run.")
            if screen_row.status != "open":
                raise StaleAnswerError("This screen was already answered or is no longer current.")
            screen = ScreenPayload.model_validate(screen_row.payload)
            validate_answer(screen, answer)
            now = self.clock.now()
            screen_row.status = "expired" if answer.action == "expired" else "answered"
            screen_row.answered_at = now
            screen_row.answer = answer.model_dump(mode="json")
            await session.execute(
                update(ScreenRow)
                .where(
                    ScreenRow.run_id == run_id,
                    ScreenRow.status == "open",
                    ScreenRow.screen_id != screen_row.screen_id,
                )
                .values(status="superseded")
            )
            run = await session.get(RunRow, run_id)
            if run is not None:
                run.human_wait_ms += int((now - screen_row.created_at).total_seconds() * 1000)
                run.status = RunStatus.RUNNING.value
                if screen_row.audience in {"l1", "l2"} and answer.action != "expired":
                    run.l1_acted = True
            await session.commit()
        if wait:
            await self._advance(run_id, Command(resume=answer.model_dump(mode="json")))
        else:
            self._spawn(run_id, Command(resume=answer.model_dump(mode="json")))

    # --- the expiry sweep ---

    async def sweep_expired(self) -> int:
        now = self.clock.now()
        async with self.sessionmaker() as session:
            rows = list(
                await session.scalars(
                    select(ScreenRow).where(
                        ScreenRow.status == "open", ScreenRow.expires_at.is_not(None), ScreenRow.expires_at < now
                    )
                )
            )
        for row in rows:
            try:
                await self.answer(row.run_id, Answer(screen_id=row.screen_id, action="expired"), wait=True)
            except (StaleAnswerError, NotFoundError):
                continue
        return len(rows)

    def start_sweeper(self) -> None:
        async def loop() -> None:
            while True:
                await asyncio.sleep(self.settings.expiry_sweep_seconds)
                try:
                    await self.sweep_expired()
                except Exception:  # the sweeper must keep running; the error is logged
                    log.exception("Expiry sweep failed")

        self._sweeper = asyncio.create_task(loop(), name="expiry-sweeper")

    async def stop(self) -> None:
        if self._sweeper is not None:
            self._sweeper.cancel()
        for task in list(self._tasks.values()):
            task.cancel()

    # --- state and bookkeeping ---

    async def state(self, run_id: str) -> WorkflowState | None:
        snapshot = await self.graph.aget_state({"configurable": {"thread_id": run_id}})
        if not snapshot or not snapshot.values:
            return None
        values = snapshot.values
        return values if isinstance(values, WorkflowState) else WorkflowState.model_validate(values)

    async def _run_row(self, run_id: str) -> RunRow:
        async with self.sessionmaker() as session:
            row = await session.get(RunRow, run_id)
        if row is None:
            raise NotFoundError(f"No run {run_id}.")
        return row

    async def _set_run(self, run_id: str, **values: Any) -> None:
        async with self.sessionmaker() as session:
            await session.execute(update(RunRow).where(RunRow.run_id == run_id).values(**values))
            await session.commit()

    async def _add_working_time(self, run_id: str, seconds: float) -> None:
        async with self.sessionmaker() as session:
            await session.execute(
                update(RunRow)
                .where(RunRow.run_id == run_id)
                .values(agent_working_ms=RunRow.agent_working_ms + int(seconds * 1000))
            )
            await session.commit()

    async def _retry_state(self, run_id: str, notice: RetryNotice | None) -> None:
        if notice is None:
            values: dict[str, Any] = {}
        else:
            next_at = self.clock.now() + timedelta(seconds=notice.wait_seconds)
            values = {
                "step": notice.step,
                "next_attempt": notice.next_attempt,
                "of_attempts": notice.of_attempts,
                "next_attempt_at": next_at.isoformat(),
            }
        await self._set_run(run_id, retry_state=values)
        self.bus.publish(run_id, {"type": "retry", "run_id": run_id, **values})

    def request_send_to_l1(self, run_id: str) -> None:
        """Stop any retry that is waiting for this run."""
        self._cancel.setdefault(run_id, asyncio.Event()).set()

    # --- the failure path, seen from the API ---

    async def _open_store_screen(self, run_id: str, kind: str) -> ScreenRow | None:
        async with self.sessionmaker() as session:
            return await session.scalar(
                select(ScreenRow).where(ScreenRow.run_id == run_id, ScreenRow.status == "open", ScreenRow.kind == kind)
            )

    async def retry(self, run_id: str, *, wait: bool = False) -> None:
        """Try again: continue from the step that failed. Refused once an L1 person has acted on the ticket."""
        row = await self._run_row(run_id)
        screen = await self._open_store_screen(run_id, "unavailable")
        if row.l1_acted or screen is None:
            raise StaleAnswerError("L1 support has the ticket, so the assistant is not tried again.")
        self._cancel[run_id] = asyncio.Event()
        await self.platform.update_ticket(
            row.ticket_id, {"status": "in_progress"}, "AI Assistant", key=f"{run_id}:retry:{screen.screen_id}"
        )
        await self.answer(run_id, Answer(screen_id=screen.screen_id, action="try_again"), wait=wait)

    async def send_to_l1(self, run_id: str, *, wait: bool = False) -> None:
        """Hand the ticket to L1 as it is: stop any waiting retry, or answer the store's open screen."""
        self.request_send_to_l1(run_id)
        for kind, action in (("unavailable", "send_to_l1"), ("no_runbook", "send_to_l1")):
            screen = await self._open_store_screen(run_id, kind)
            if screen is not None:
                await self.answer(run_id, Answer(screen_id=screen.screen_id, action=action), wait=wait)
                return
        for kind in ("question", "steps", "approval"):
            screen = await self._open_store_screen(run_id, kind)
            if screen is not None:
                await self.answer(run_id, Answer(screen_id=screen.screen_id, action="need_person"), wait=wait)
                return

    async def recover(self) -> int:
        """On startup: a run that was in the middle of a step goes down the failure path, as if that step had
        failed, with no model call. The store sees the not-working screen with Try again, which continues from the
        step that was cut off, and L1 gets its screen and actions. Runs that wait for a person keep their screen."""
        async with self.sessionmaker() as session:
            rows = list(await session.scalars(select(RunRow).where(RunRow.status == RunStatus.RUNNING.value)))
        for row in rows:
            await self.recover_run(row)
        return len(rows)

    async def recover_run(self, row: RunRow) -> None:
        """One run that was mid-step when the service stopped."""
        config = {"configurable": {"thread_id": row.run_id}}
        snapshot = await self.graph.aget_state(config)
        pending = list(snapshot.next) if snapshot is not None else []
        waiting = snapshot is not None and any(task.interrupts for task in snapshot.tasks)
        if not pending or not snapshot.values or waiting:
            await self._recover_without_graph(row)
            return
        node = pending[0]
        await self.recorder.fail_unfinished(row.run_id, f"{node} was cut off by a service restart")
        if node in RETRYABLE:
            values = snapshot.values
            state = values if isinstance(values, WorkflowState) else WorkflowState.model_validate(values)
            step = RESTART_STEP_NAMES.get(node, node)
            error = StepError(
                step=step,
                error_class="assistant_unavailable",
                message="The service restarted while this step was running.",
                at=self.clock.now().isoformat(),
            )
            update_values = {
                "failed_step": step,
                "failed_node": node,
                "errors": [*state.errors, error],
                "route": "failure",
            }
            await self.graph.aupdate_state(config, update_values, as_node=node)
        # Carry on from the checkpoint: the failure node and its wait, or a node that had not started yet.
        self._spawn(row.run_id, None)

    async def _recover_without_graph(self, row: RunRow) -> None:
        """A run with no step to continue from: hand the ticket to L1 as it is."""
        package = {
            "ticket_status": "with_l1",
            "reason": "The service restarted while the assistant was working. Carry on with the ticket.",
            "recommendation": "needs_l1_person",
            "assistant_unavailable": True,
        }
        await self.platform.hand_to_l1(row.ticket_id, row.run_id, package, key=f"{row.run_id}:recovered")
        await self._set_run(
            row.run_id,
            status=RunStatus.ASSISTANT_UNAVAILABLE.value,
            failed_step="service restart",
            finished_at=self.clock.now(),
        )
