"""The failure path end to end. Nothing fails silently: the ticket is
with L1 at once, the store manager sees a plain screen, no check is skipped, and try again continues from the
step that failed."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from agent_suite.core.clock import FakeClock
from agent_suite.db.models import LlmCallRow, RunStepRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.exceptions import FatalLlmError, RefusalError, StaleAnswerError, TransientLlmError
from agent_suite.domain.models import AnswerReading, RunMode
from tests.e2e.harness import make_runner, run_row, start
from tests.e2e.test_session_flows import first_pass, press, screen_for, store_comments, ticket_status
from tests.fakes import ScriptedTransport, json_answer
from tests.forms import understand_form
from tests.helpers import insert_ticket
from tests.plans import StubbedSearch, diagnosis, script_diagnosis


@pytest.fixture
async def stub(indexed: None, kb_dirs: list[Path]) -> StubbedSearch:
    return StubbedSearch(get_sessionmaker(), kb_dirs)


async def test_a_refusal_sends_the_ticket_to_l1(checkpointer: Any, stub: StubbedSearch) -> None:
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    transport.add("diagnose", 1, RefusalError("The model declined."))
    runner = make_runner(checkpointer, stub, transport)
    ticket_id = await insert_ticket()
    run_id = await start(runner, ticket_id)
    assert (await run_row(run_id)).status == "assistant_unavailable"
    store = await screen_for(run_id)
    assert store.kind == "unavailable" and store.payload["buttons"] == ["send_to_l1", "try_again"]
    assert "Error" not in store.payload["title"] and "Refusal" not in str(store.payload["lines"])
    assert (await screen_for(run_id, "l1")).kind == "l1_wait"
    assert await ticket_status(ticket_id) == "with_l1"


async def test_assistant_down_from_the_start_and_l1_closes_by_hand(checkpointer: Any, stub: StubbedSearch) -> None:
    clock = FakeClock(start=datetime.now(UTC))
    runner = make_runner(checkpointer, stub, ScriptedTransport(), clock=clock, llm_mode="down")
    ticket_id = await insert_ticket()
    run_id = await start(runner, ticket_id)
    assert clock.slept == [10, 30, 60]  # the retry notice shows each wait before the next attempt
    async with get_sessionmaker()() as session:
        attempts = list(await session.scalars(select(LlmCallRow.attempt).where(LlmCallRow.run_id == run_id)))
        failure = await session.scalar(
            # The failure step writes two rows: the hand-over (done) and the wait screen after it (waiting).
            select(RunStepRow).where(
                RunStepRow.run_id == run_id, RunStepRow.step == "failure", RunStepRow.status == "done"
            )
        )
    assert attempts == [1, 2, 3, 4]
    assert failure is not None and failure.detail["top_runbooks"][0]["doc_id"] == "runbooks/printer-offline.md"
    state = await runner.state(run_id)
    assert state is not None and state.lookups is not None
    assert state.lookups.store is not None and state.lookups.ticket_asset is not None and state.lookups.sla is not None
    assert (await run_row(run_id)).status == "assistant_unavailable"
    await press(runner, run_id, "resolve", audience="l1")
    assert await ticket_status(ticket_id) == "closed"
    with pytest.raises(StaleAnswerError):
        await runner.retry(run_id, wait=True)


async def test_a_failure_mid_session_keeps_the_answers_and_try_again_continues(
    checkpointer: Any, stub: StubbedSearch
) -> None:
    transport = first_pass(diagnosis())
    transport.add(
        "interpret_answer",
        1,
        FatalLlmError("HTTP 400"),
        json_answer(AnswerReading(fits=True, option_id="printed")),
    )
    runner = make_runner(checkpointer, stub, transport)
    ticket_id = await insert_ticket()
    run_id = await start(runner, ticket_id)
    await press(runner, run_id, "submit", text="a page with test lines came out")
    state = await runner.state(run_id)
    assert state is not None and state.failed_step == "guided" and len(state.guided.answers) == 1
    assert (await screen_for(run_id)).kind == "unavailable"

    await runner.retry(run_id, wait=True)
    screen = await screen_for(run_id)
    assert screen.kind == "steps" and screen.payload["title"] == "Restart the POS program"
    assert await ticket_status(ticket_id) == "in_progress"


async def test_a_restart_during_a_step_shows_the_run_to_l1(checkpointer: Any, stub: StubbedSearch) -> None:
    runner = make_runner(checkpointer, stub, ScriptedTransport())
    ticket_id = await insert_ticket()
    run_id = await runner.create_run(ticket_id, RunMode.INTERACTIVE, hide_history=True, purpose="dev")
    assert await runner.recover() >= 1
    row = await run_row(run_id)
    assert row.status == "assistant_unavailable" and row.failed_step == "service restart"
    assert await ticket_status(ticket_id) == "with_l1"


async def test_when_check_cannot_run_nothing_reaches_the_store(checkpointer: Any, stub: StubbedSearch) -> None:
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    script_diagnosis(transport, diagnosis(), 1)
    from tests.plans import L1_TEXT, STORE_TEXT

    transport.add("write_store", 1, json_answer(STORE_TEXT))
    transport.add("write_l1", 1, json_answer(L1_TEXT))
    transport.add("check", 1, FatalLlmError("HTTP 400"))
    runner = make_runner(checkpointer, stub, transport)
    ticket_id = await insert_ticket()
    run_id = await start(runner, ticket_id)
    state = await runner.state(run_id)
    assert state is not None and state.drafts.check_state == "not_checked"
    assert await store_comments(ticket_id) == []
    assert await ticket_status(ticket_id) == "with_l1"


async def test_send_to_l1_during_a_retry_wait_stops_the_retries(checkpointer: Any, stub: StubbedSearch) -> None:
    clock = FakeClock(start=datetime.now(UTC))
    transport = ScriptedTransport({("understand", 1): [TransientLlmError("overloaded")]})
    runner = make_runner(checkpointer, stub, transport, clock=clock)
    ticket_id = await insert_ticket()
    run_id = await runner.create_run(ticket_id, RunMode.INTERACTIVE, hide_history=True, purpose="dev")
    runner.request_send_to_l1(run_id)  # pressed while the first retry wait runs
    await runner.run_to_end(run_id, runner.initial_state(run_id, ticket_id, RunMode.INTERACTIVE, True, "dev"))
    assert transport.count("understand") == 1 and clock.slept == []
    store = await screen_for(run_id)
    assert store.payload["title"] == "Your ticket is with L1 support"
    assert await ticket_status(ticket_id) == "with_l1"
    await press(runner, run_id, "resolve", audience="l1")
    with pytest.raises(StaleAnswerError):
        await runner.retry(run_id, wait=True)


class HangsAt(ScriptedTransport):
    """Answers like a scripted transport, but the first call of one step never returns: the service stops there."""

    def __init__(self, base: ScriptedTransport, step: str) -> None:
        super().__init__()
        self.script = base.script
        self.hang_step = step
        self.reached = asyncio.Event()

    async def send(self, params: dict[str, Any], time_limit_s: float, step: str, call_no: int) -> dict[str, Any]:
        if step == self.hang_step:
            self.reached.set()
            await asyncio.Event().wait()
        return await super().send(params, time_limit_s, step, call_no)


async def test_a_run_cut_off_by_a_restart_goes_down_the_failure_path(checkpointer: Any, stub: StubbedSearch) -> None:
    """The service stops during Check. On startup the run goes down the failure path with no model call: the
    store gets the not-working screen with Try again, L1 gets its screen, and L1 can close the ticket by hand."""
    transport = HangsAt(first_pass(diagnosis()), "check")
    runner = make_runner(checkpointer, stub, transport)
    ticket_id = await insert_ticket()
    run_id = await runner.create_run(ticket_id, RunMode.INTERACTIVE, hide_history=True, purpose="dev")
    runner.start(run_id, runner.initial_state(run_id, ticket_id, RunMode.INTERACTIVE, True, "dev"))
    await asyncio.wait_for(transport.reached.wait(), timeout=20)
    task = runner._tasks[run_id]
    task.cancel()  # the service stops in the middle of Check
    with contextlib.suppress(asyncio.CancelledError):
        await task
    row = await run_row(run_id)
    assert row.status == "running"

    restarted_transport = ScriptedTransport()
    restarted = make_runner(checkpointer, stub, restarted_transport)  # a new process on the same database
    await restarted.recover_run(row)
    await restarted.wait_idle(run_id)

    assert restarted_transport.count() == 0  # no model call on the way to L1
    assert (await run_row(run_id)).status == "assistant_unavailable"
    assert (await screen_for(run_id)).kind == "unavailable"  # the store: not working, Try again, Send to L1
    assert await screen_for(run_id, audience="l1") is not None  # L1 has its screen and actions
    state = await restarted.state(run_id)
    assert state is not None and state.failed_node == "check" and state.failed_step == "check"
    async with get_sessionmaker()() as session:
        steps = list(await session.scalars(select(RunStepRow).where(RunStepRow.run_id == run_id)))
    cut = [s for s in steps if s.step == "check"]
    assert cut and cut[-1].status == "failed" and "service restart" in cut[-1].summary
    assert not any(s.status == "running" for s in steps)
    await press(restarted, run_id, "resolve", audience="l1")
    assert await ticket_status(ticket_id) == "closed"
