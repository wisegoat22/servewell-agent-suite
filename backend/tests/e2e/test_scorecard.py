"""The scorecard stops after three failed tickets in a row and continues later from where it stopped,
and failed tickets are reported apart from wrong answers."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_suite.config import get_settings
from agent_suite.core.clock import FakeClock
from agent_suite.db.session import get_sessionmaker
from agent_suite.evaluation.dataset import load_labels, load_tickets
from agent_suite.evaluation.scorecard import run_scorecard
from tests.e2e.harness import make_runner
from tests.fakes import ScriptedTransport, json_answer
from tests.forms import understand_form
from tests.plans import StubbedSearch, handover_diagnosis, script_loop_two

TICKETS = ["INC-00316", "INC-00068", "INC-00114", "INC-00288"]


async def test_scorecard_stops_after_three_failures_and_continues(
    checkpointer: Any, indexed: None, kb_dirs: list[Path]
) -> None:
    settings = get_settings()
    tickets, labels = load_tickets(settings.pack_dir), load_labels(settings.pack_dir)
    stub = StubbedSearch(get_sessionmaker(), kb_dirs)
    down = make_runner(
        checkpointer, stub, ScriptedTransport(), clock=FakeClock(start=datetime.now(UTC)), llm_mode="down"
    )
    first = await run_scorecard(down, name="test", kind="scorecard", ticket_ids=TICKETS, tickets=tickets, labels=labels)
    rows = first.metrics["rows"]
    # Two tickets run at once, so the one in flight when the third fails still finishes.
    assert first.status == "stopped" and len(rows) in {3, 4} and all(r["status"] == "failed" for r in rows)
    summary = first.metrics["summary"]
    assert summary["failed"] == [r["ticket_id"] for r in rows] and summary["routing"]["n"] == 0

    transport = ScriptedTransport()
    for n in range(1, 5):
        transport.add("understand", n, json_answer(understand_form()))
    script_loop_two(transport, handover_diagnosis())
    working = make_runner(checkpointer, stub, transport)
    first.metrics = {"rows": rows[:2]}  # keep two failures; the third ticket is tried again
    async with get_sessionmaker()() as session:
        await session.merge(first)
        await session.commit()
    again = await run_scorecard(
        working,
        name="test",
        kind="scorecard",
        ticket_ids=TICKETS[:3],
        tickets=tickets,
        labels=labels,
        resume_id=first.id,
    )
    assert again.id == first.id and again.status == "completed"
    statuses = {r["ticket_id"]: r["status"] for r in again.metrics["rows"]}
    assert list(statuses.values()).count("completed") == 1 and len(statuses) == 3
    assert again.metrics["summary"]["baselines"]["always_l2"]["routing"]["n"] == 3
