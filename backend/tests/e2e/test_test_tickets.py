"""Test tickets and a store's history: two form tickets are not the same issue just because neither has a
subcategory, and the demo reset closes every ticket raised while testing and keeps it out of the history."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agent_suite.db.models import TicketRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.models import RunMode
from agent_suite.services.demo import reset_demo
from agent_suite.services.platform.data import TEST_TAG, find_related_tickets
from agent_suite.services.platform.local import LocalPlatform
from tests.e2e.harness import make_runner, start
from tests.e2e.test_session_flows import first_pass
from tests.helpers import insert_ticket
from tests.plans import diagnosis

BASE = datetime(2026, 10, 1, 10, 0, tzinfo=UTC)
FORM = {"source": "form", "store_id": "SW-0111", "asset_id": "", "category": "", "subcategory": "", "priority": ""}


async def test_form_tickets_with_no_subcategory_are_not_the_same_issue(
    checkpointer: Any, platform: LocalPlatform
) -> None:
    for days in (1, 2, 3):
        await insert_ticket(**FORM, date_opened=BASE - timedelta(days=days), subject="Card reader slow")
    ticket_id = await insert_ticket(**FORM, date_opened=BASE, subject="Printer not working")
    runner = make_runner(checkpointer, platform, first_pass(diagnosis()))
    run_id = await start(runner, ticket_id, RunMode.ONE_PASS)

    state = await runner.state(run_id)
    assert state is not None and state.lookups is not None
    assert len(state.lookups.related_tickets) == 3  # the store's earlier tickets are still read
    assert state.lookups.same_issue_count_30_days == 0
    assert not any("same issue" in o for o in state.lookups.priority_overrides)


async def test_a_device_confirmed_later_counts_its_own_earlier_tickets(
    checkpointer: Any, platform: LocalPlatform
) -> None:
    opened = datetime(2026, 8, 20, 10, 0, tzinfo=UTC)  # 15:30 in the store, outside peak hours
    plain = {**FORM, "store_id": "SW-0048", "system_version": ""}
    for days in (1, 2):
        await insert_ticket(**{**plain, "asset_id": "PRN-0048-P1"}, date_opened=opened - timedelta(days=days))
    await insert_ticket(**plain, date_opened=opened - timedelta(days=3), subject="Card reader slow")
    ticket_id = await insert_ticket(**plain, date_opened=opened, subject="Printer not working")
    transport = first_pass(diagnosis())  # Understand settles on PRN-0048-P1
    runner = make_runner(checkpointer, platform, transport)
    run_id = await start(runner, ticket_id, RunMode.ONE_PASS)

    state = await runner.state(run_id)
    assert state is not None and state.lookups is not None
    assert len(state.lookups.related_tickets) == 2 and state.lookups.same_issue_count_30_days == 2
    assert any("same issue" in o for o in state.lookups.priority_overrides) and state.lookups.priority == "P2"

    sent = [(step, json.dumps(params["messages"])) for step, _, params in transport.calls]
    understand = next(text for step, text in sent if step == "understand")
    diagnose = next(text for step, text in sent if step == "diagnose")
    assert "earlier_tickets_same_store_30_days" in understand  # no device is known yet
    assert "earlier_tickets_same_device_30_days" in diagnose and "Card reader slow" not in diagnose
    store = await platform.get_store("SW-0048")
    assert store is not None
    assert all(store.region_manager not in text and store.support_phone not in text for _, text in sent)


async def test_the_demo_reset_closes_test_tickets_and_keeps_them_out_of_history() -> None:
    earlier = await insert_ticket(**{**FORM, "store_id": "SW-0032"}, date_opened=BASE - timedelta(days=1))
    async with get_sessionmaker()() as session:
        before = await find_related_tickets(session, "SW-0032", "", BASE, 30)
    assert earlier in [t.ticket_id for t in before]

    result = await reset_demo()

    assert result["test_tickets_closed"] >= 1
    async with get_sessionmaker()() as session:
        row = await session.get(TicketRow, earlier)
        assert row is not None and row.status == "closed" and TEST_TAG in row.tags
        after = await find_related_tickets(session, "SW-0032", "", BASE, 30)
        sample = await session.get(TicketRow, "INC-00316")
        assert sample is not None and TEST_TAG not in (sample.tags or [])  # sample tickets are untouched
    assert earlier not in [t.ticket_id for t in after]


class CountedNames(LocalPlatform):
    reads = 0

    async def known_system_names(self) -> set[str]:
        self.reads += 1
        return await super().known_system_names()


async def test_the_names_of_all_systems_are_read_only_when_the_ticket_names_one(
    checkpointer: Any, indexed: None, kb_dirs: list[Path]
) -> None:
    platform = CountedNames(get_sessionmaker(), kb_dirs)

    async def unknown_systems_of(system_version: str) -> list[str]:
        ticket_id = await insert_ticket(system_version=system_version)
        runner = make_runner(checkpointer, platform, first_pass(diagnosis()))
        run_id = await start(runner, ticket_id, RunMode.ONE_PASS)
        state = await runner.state(run_id)
        assert state is not None and state.lookups is not None
        return state.lookups.unknown_systems

    assert await unknown_systems_of("") == [] and platform.reads == 0
    assert await unknown_systems_of("EpsonTM-T88VI v1.12") == [] and platform.reads == 1
    assert await unknown_systems_of("OrbitalPrint v9") == ["OrbitalPrint"] and platform.reads == 2
