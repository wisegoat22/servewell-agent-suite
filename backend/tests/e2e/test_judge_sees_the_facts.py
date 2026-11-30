"""The judge calls a fact unsupported when nothing it was sent holds it. So every fact the writers are sent must be in
the judge's message too, in the first pass and in the closing pass. These tests compare the requests themselves."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from agent_suite.config import get_settings
from agent_suite.db.loader import reset_demo_device_status
from agent_suite.db.session import get_sessionmaker, get_sync_engine
from agent_suite.domain.models import RunMode
from tests.e2e.harness import make_runner, start
from tests.e2e.test_session_flows import closing, first_pass, press
from tests.fakes import ScriptedTransport
from tests.helpers import insert_ticket
from tests.plans import StubbedSearch, diagnosis, fix_diagnosis

# What a writer is told to do rather than a fact; fix_offered is the decision's automation_allowed.
NOT_FACTS = {"what_happens_next", "fix_offered", "closing"}
# The same fact, under the name it has in the judge's message.
JUDGE_NAMES = {"device": "asset_id", "question": "text", "priority_base_from": "base_from"}


@pytest.fixture
async def stub(indexed: None, kb_dirs: list[Path]) -> StubbedSearch:
    with Session(get_sync_engine()) as session:  # the simulated reading: print service stopped, 3 jobs queued
        reset_demo_device_status(session, get_settings().seeds_dir)
        session.commit()
    return StubbedSearch(get_sessionmaker(), kb_dirs)


def message_text(params: dict[str, Any]) -> str:
    return "\n".join(block["text"] for block in params["messages"][0]["content"])


def sent(transport: ScriptedTransport, step: str, call_no: int) -> str:
    [params] = [params for s, n, params in transport.calls if (s, n) == (step, call_no)]
    return message_text(params)


def case_of(text: str) -> Any:
    return json.loads(text.split("<case>\n", 1)[1].split("\n</case>", 1)[0])


def facts(value: Any, key: str = "", in_list: bool = False) -> Iterator[str]:
    """Each field with its name and value, as it stands in JSON. A text in a list has no name of its own."""
    if key in NOT_FACTS:
        return
    if isinstance(value, dict):
        for name, item in value.items():
            yield from facts(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from facts(item, key, in_list=True)
    elif value not in (None, ""):
        yield json.dumps(value) if in_list else f'"{JUDGE_NAMES.get(key, key)}": {json.dumps(value)}'


def missing_from_judge(transport: ScriptedTransport, call_no: int, writers: tuple[str, ...]) -> dict[str, list[str]]:
    judge = sent(transport, "check", call_no)
    return {
        writer: lost
        for writer in writers
        if (lost := [f for f in facts(case_of(sent(transport, writer, call_no))) if f not in judge])
    }


async def test_the_judge_is_sent_every_fact_the_writers_are_sent(checkpointer: Any, stub: StubbedSearch) -> None:
    transport = first_pass(fix_diagnosis())
    closing(transport, store=True)
    runner = make_runner(checkpointer, stub, transport)
    run_id = await start(runner, await insert_ticket(category="", subcategory=""))
    await press(runner, run_id, "submit", choice="printed")
    await press(runner, run_id, "done")
    await press(runner, run_id, "approve")
    await press(runner, run_id, "submit", choice="printed")

    assert missing_from_judge(transport, 1, ("write_store", "write_l1")) == {}
    assert missing_from_judge(transport, 2, ("write_store", "write_l1")) == {}
    ticket = json.loads(sent(transport, "check", 1).split("<ticket>\n", 1)[1].split("\n</ticket>", 1)[0])
    assert ticket["category"] == ""  # an empty field reaches the judge as empty


async def test_the_judge_is_sent_every_fact_of_the_l2_handoff(checkpointer: Any, stub: StubbedSearch) -> None:
    transport = first_pass(diagnosis(should_escalate=True, l1_recommendation="escalate_to_l2"), handoff=True)
    runner = make_runner(checkpointer, stub, transport)
    await start(runner, await insert_ticket(), RunMode.ONE_PASS)
    assert missing_from_judge(transport, 1, ("write_store", "write_l1", "write_handoff")) == {}


async def test_the_judge_never_gets_the_description_or_the_contact(checkpointer: Any, stub: StubbedSearch) -> None:
    transport = first_pass(diagnosis())
    runner = make_runner(checkpointer, stub, transport)
    await start(
        runner, await insert_ticket(description="Only in the description: the blue lamp hums."), RunMode.ONE_PASS
    )
    judge = sent(transport, "check", 1)
    assert "blue lamp" not in judge and "Test Person" not in judge and "90000-11111" not in judge
