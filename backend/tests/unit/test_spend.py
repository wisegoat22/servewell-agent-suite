"""The spending cap reads a running total per purpose, and the total always equals the ledger."""

from __future__ import annotations

import asyncio

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent_suite.core.clock import FakeClock
from agent_suite.db.models import SpendLedgerRow, SpendTotalRow
from agent_suite.db.session import get_sessionmaker, get_sync_engine
from agent_suite.domain.exceptions import LimitReachedError
from agent_suite.services.costs import Usage, record_spend, spend_by_purpose, total_spend
from agent_suite.services.llm_gateway import CallBudget, StepMeter
from tests.conftest import _BACKEND
from tests.fakes import ScriptedTransport, json_answer
from tests.helpers import sent_queries
from tests.unit.test_gateway import GOOD, gateway, request


def budget(purpose: str) -> CallBudget:
    return CallBudget(run_id=None, purpose=purpose, step_deadline=1e9, stretch_deadline=1e9, meter=StepMeter())


async def ledger_by_purpose() -> dict[str, float]:
    async with get_sessionmaker()() as session:
        rows = await session.execute(
            select(SpendLedgerRow.purpose, func.sum(SpendLedgerRow.cost_usd)).group_by(SpendLedgerRow.purpose)
        )
        return {purpose: float(total) for purpose, total in rows.all()}


async def totals() -> dict[str, float]:
    async with get_sessionmaker()() as session:
        rows = await session.execute(select(SpendTotalRow.purpose, SpendTotalRow.cost_usd))
        return {purpose: float(total) for purpose, total in rows.all()}


async def test_the_totals_equal_the_ledger_also_after_calls_at_the_same_moment() -> None:
    before = await totals()
    calls = 8
    transport = ScriptedTransport({("write_store", n): [json_answer(GOOD)] for n in range(calls)})
    model = gateway(transport, FakeClock())
    await asyncio.gather(*(model.call(request(call_no=n), budget("probe" if n % 2 else "test")) for n in range(calls)))
    after = await totals()
    assert after == pytest.approx(await ledger_by_purpose())
    assert after["probe"] > before.get("probe", 0.0) and after["test"] > before.get("test", 0.0)
    async with get_sessionmaker()() as session:
        assert await total_spend(session) == pytest.approx(sum(after.values()))
        assert await spend_by_purpose(session) == {purpose: round(cost, 4) for purpose, cost in after.items()}


async def test_a_model_call_does_not_add_up_the_ledger() -> None:
    transport = ScriptedTransport({("write_store", 1): [json_answer(GOOD)]})
    with sent_queries() as sent:
        await gateway(transport, FakeClock()).call(request(), budget("probe"))
    assert any("FROM spend_totals" in statement for statement in sent)
    assert not any("FROM spend_ledger" in statement for statement in sent)


async def test_the_cap_counts_what_every_purpose_has_spent() -> None:
    async with get_sessionmaker()() as session:
        await record_spend(session, purpose="probe", run_id=None, model="m", usage=Usage(), cost=0.5)
        await session.commit()
        spent = await total_spend(session)
    transport = ScriptedTransport({("write_store", 1): [json_answer(GOOD)]})
    with pytest.raises(LimitReachedError) as caught:
        await gateway(transport, FakeClock(), max_spend_usd=spent + 0.0001).call(request(), budget("demo"))
    assert caught.value.limit == "spend_total" and transport.count() == 0


async def test_a_call_that_is_rolled_back_leaves_neither_a_row_nor_a_total() -> None:
    before = await totals()
    async with get_sessionmaker()() as session:
        await record_spend(session, purpose="probe", run_id=None, model="m", usage=Usage(), cost=1.0)
        await session.rollback()
    assert await totals() == before and before == pytest.approx(await ledger_by_purpose())


def test_the_migration_starts_from_what_the_ledger_holds() -> None:
    with Session(get_sync_engine()) as session:
        session.add(SpendLedgerRow(purpose="cost_check", model="m", cost_usd=0.25))  # spent before the table existed
        session.commit()
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    command.downgrade(config, "5d1a0c7e9b34")
    command.upgrade(config, "head")
    with Session(get_sync_engine()) as session:
        ledger = session.execute(
            select(SpendLedgerRow.purpose, func.sum(SpendLedgerRow.cost_usd)).group_by(SpendLedgerRow.purpose)
        )
        kept = {row.purpose: row.cost_usd for row in session.scalars(select(SpendTotalRow))}
        assert kept == pytest.approx({purpose: float(total) for purpose, total in ledger.all()})
        assert kept["cost_check"] == pytest.approx(0.25)
