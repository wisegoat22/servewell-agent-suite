"""The agents' own limits, through the real graph: six read calls and eight model turns for
Understand, eight tool calls for Diagnose."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.models import RunMode
from tests.e2e.harness import make_runner, start
from tests.fakes import ScriptedTransport, json_answer, tool_call, tool_turn
from tests.forms import understand_form
from tests.plans import RUNBOOK, StubbedSearch, diagnosis, handover_diagnosis, script_loop_two


@pytest.fixture
async def stub(indexed: None, kb_dirs: list[Path]) -> StubbedSearch:
    return StubbedSearch(get_sessionmaker(), kb_dirs)


async def test_understand_stops_at_six_read_calls_and_ten_turns(checkpointer: Any, stub: StubbedSearch) -> None:
    transport = ScriptedTransport()
    for turn in range(1, 11):
        transport.add("understand", turn, tool_turn(tool_call("get_store", {})))
    script_loop_two(transport, handover_diagnosis())
    runner = make_runner(checkpointer, stub, transport)
    run_id = await start(runner, "INC-00316", RunMode.ONE_PASS)

    assert transport.count("understand") == 10  # the tenth turn is the last
    last_turn = json.dumps(transport.calls[9][2]["messages"])
    assert "The limit of lookups for this run is reached" in last_turn  # the seventh read call was not run
    assert "This is your last turn" in last_turn
    state = await runner.state(run_id)
    assert state is not None and state.understand_read_calls == 6 and state.diagnosis is not None


async def test_diagnose_stops_at_eight_tool_calls(checkpointer: Any, stub: StubbedSearch) -> None:
    reads = [tool_call("get_document", {"doc_id": RUNBOOK}) for _ in range(5)]
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    transport.add("diagnose", 1, tool_turn(*reads))
    transport.add("diagnose", 2, tool_turn(*[tool_call("get_document", {"doc_id": RUNBOOK}) for _ in range(5)]))
    script_loop_two(transport, writes=1)
    transport.add("diagnose", 3, json_answer(diagnosis()))
    runner = make_runner(checkpointer, stub, transport)
    run_id = await start(runner, "INC-00316", RunMode.ONE_PASS)

    assert transport.count("diagnose") == 3  # two tool turns, then straight to the final call
    final = transport.calls[3][2]
    sent = json.dumps(final["messages"])
    assert sent.count("The limit of tool calls for this diagnosis is reached") == 2
    assert "That was the last tool call you may make" in sent and final["tool_choice"] == {"type": "none"}
    state = await runner.state(run_id)
    assert state is not None and state.diagnose_tool_calls == 8


async def test_a_new_ticket_with_no_priority_or_category(checkpointer: Any, stub: StubbedSearch) -> None:
    """Unit test 24: it starts at P3 with the General SLA, and the SLA is looked up again once the category is
    known from the text."""
    from sqlalchemy import select

    from agent_suite.db.models import ToolCallRow
    from tests.helpers import insert_ticket

    ticket_id = await insert_ticket(priority="", category="", subcategory="", asset_id="", system_version="")
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form(category_from_text="Printers"))]})
    script_loop_two(transport, handover_diagnosis())
    runner = make_runner(checkpointer, stub, transport)
    run_id = await start(runner, ticket_id, RunMode.ONE_PASS)
    state = await runner.state(run_id)
    assert state is not None and state.lookups is not None
    assert state.lookups.base_priority == "P3" and state.lookups.category_used == "Printers"
    async with get_sessionmaker()() as session:
        categories = [
            args["category"]
            for args in await session.scalars(
                select(ToolCallRow.arguments)
                .where(ToolCallRow.run_id == run_id, ToolCallRow.tool == "get_sla")
                .order_by(ToolCallRow.id)
            )
        ]
    assert categories[0] == "General" and "Printers" in categories
