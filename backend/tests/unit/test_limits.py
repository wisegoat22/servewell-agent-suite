"""The limits that the other test files do not cover, one test each."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_suite.core.clock import FakeClock
from agent_suite.db.models import RunRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.exceptions import LimitReachedError, TransientLlmError
from agent_suite.domain.models import KbDocument, Ticket
from agent_suite.engine.screens import AnswerEntry
from agent_suite.engine.tools.read_tools import render_result
from agent_suite.engine.views import model_ticket_view
from agent_suite.services.llm_gateway import CallBudget, StepMeter
from tests.fakes import ScriptedTransport
from tests.helpers import insert_ticket
from tests.unit.test_gateway import budget, gateway, request


async def test_a_run_that_reached_its_cost_limit_makes_no_more_calls() -> None:
    clock = FakeClock()
    ticket_id = await insert_ticket()
    async with get_sessionmaker()() as session:
        session.add(
            RunRow(
                run_id="RUN-costlimit01",
                ticket_id=ticket_id,
                mode="one_pass",
                status="running",
                thread_id="RUN-costlimit01",
                llm_mode="live",
                total_cost_usd=1.6,
            )
        )
        await session.commit()
    transport = ScriptedTransport()
    with pytest.raises(LimitReachedError) as caught:
        now = clock.monotonic()
        limited = CallBudget(
            run_id="RUN-costlimit01",
            purpose="dev",
            step_deadline=now + 480,
            stretch_deadline=now + 600,
            meter=StepMeter(),
        )
        await gateway(transport, clock).call(request(), limited)
    assert caught.value.limit == "spend_run" and transport.count() == 0


async def test_retries_stop_at_the_stretch_limit() -> None:
    clock = FakeClock()
    transport = ScriptedTransport({("write_store", 1): [TransientLlmError("503")] * 4})
    with pytest.raises(TransientLlmError):
        await gateway(transport, clock).call(request(), budget(clock, step_seconds=480, stretch=25))
    assert clock.slept == [10.0]  # the 30-second wait would pass the stretch, so the retries stop


def test_a_tool_result_past_its_size_is_cut_at_a_section_break() -> None:
    content = "# Runbook\n\n" + "".join(f"## Section {n}\n" + "word " * 400 + "\n" for n in range(40))
    doc = KbDocument(
        doc_id="runbooks/x.md",
        title="X",
        doc_type="runbook",
        device_family="",
        content=content,
        content_hash="h",
        headings=[],
    )
    text, cut = render_result(doc, max_tokens=2000)
    assert cut and text.endswith("[The rest of this result was cut because it passed the size limit.]")
    assert len(text) < 2000 * 4 and "\n## Section" in text


def test_a_long_description_is_cut_for_the_model() -> None:
    ticket = Ticket(ticket_id="INC-1", description="printer " * 2000)
    view = model_ticket_view(ticket, hide_history=True, description_limit=8000)
    assert view["description"].endswith("[The rest of the description was left out: too long.]")
    assert len(view["description"]) < 8100


def test_a_typed_answer_is_limited_to_1000_characters() -> None:
    AnswerEntry(question_id="q1", kind="other", text="x" * 1000)
    with pytest.raises(ValidationError):
        AnswerEntry(question_id="q1", kind="other", text="x" * 1001)


def test_the_runner_takes_its_concurrency_from_the_settings(checkpointer: object, platform: object) -> None:
    from tests.e2e.harness import make_runner

    runner = make_runner(checkpointer, platform, ScriptedTransport(), max_concurrent_runs=2)  # type: ignore[arg-type]
    assert runner._semaphore._value == 2


async def test_the_stats_count_live_runs_only_and_record_mode_is_live() -> None:
    """Unit test 20."""
    from datetime import UTC, datetime

    from agent_suite.evaluation.ticket_stats import live_runs

    ticket_id = await insert_ticket()
    async with get_sessionmaker()() as session:
        for run_id, mode, replayed in (
            ("RUN-statslive01", "live", False),
            ("RUN-statsrec001", "record", False),
            ("RUN-statsreplay", "replay", True),
        ):
            session.add(
                RunRow(
                    run_id=run_id,
                    ticket_id=ticket_id,
                    mode="one_pass",
                    status="completed",
                    thread_id=run_id,
                    llm_mode=mode,
                    replayed=replayed,
                    purpose="statstest",
                    finished_at=datetime.now(UTC),
                )
            )
        await session.commit()
        counted = {r.run_id for r in await live_runs(session, purpose="statstest")}
    assert counted == {"RUN-statslive01", "RUN-statsrec001"}
