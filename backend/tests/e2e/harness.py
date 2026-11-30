"""Build a runner wired to scripted model responses, for flow tests."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from agent_suite.config import Settings, get_settings
from agent_suite.core.clock import Clock, SystemClock
from agent_suite.core.step_config import get_step_config
from agent_suite.db.models import LlmCallRow, RunRow, ScreenRow, ToolCallRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.models import RunMode
from agent_suite.engine.events import EventBus
from agent_suite.engine.runner import WorkflowRunner
from agent_suite.services.llm_gateway import LlmGateway
from agent_suite.services.platform.local import LocalPlatform
from tests.fakes import ScriptedTransport


def make_runner(
    checkpointer: Any,
    platform: LocalPlatform,
    transport: ScriptedTransport,
    clock: Clock | None = None,
    **overrides: Any,
) -> WorkflowRunner:
    clock = clock or SystemClock()
    settings = Settings(**{**get_settings().model_dump(), **overrides})
    gateway = LlmGateway(
        settings=settings, config=get_step_config(), sessionmaker=get_sessionmaker(), clock=clock, transport=transport
    )
    return WorkflowRunner(
        checkpointer=checkpointer,
        platform=platform,
        gateway=gateway,
        sessionmaker=get_sessionmaker(),
        clock=clock,
        bus=EventBus(),
        config=get_step_config(),
        settings=settings,
    )


async def start(
    runner: WorkflowRunner, ticket_id: str, mode: RunMode = RunMode.INTERACTIVE, purpose: str = "dev"
) -> str:
    run_id = await runner.create_run(ticket_id, mode, hide_history=True, purpose=purpose)
    await runner.run_to_end(run_id, runner.initial_state(run_id, ticket_id, mode, True, purpose))
    return run_id


async def counts(run_id: str) -> dict[str, int]:
    async with get_sessionmaker()() as session:
        llm = await session.scalar(select(func.count()).select_from(LlmCallRow).where(LlmCallRow.run_id == run_id))
        tools = await session.scalar(select(func.count()).select_from(ToolCallRow).where(ToolCallRow.run_id == run_id))
        lookups = await session.scalar(
            select(func.count())
            .select_from(ToolCallRow)
            .where(ToolCallRow.run_id == run_id, ToolCallRow.step == "lookups")
        )
    return {"llm": int(llm or 0), "tools": int(tools or 0), "lookups": int(lookups or 0)}


async def run_row(run_id: str) -> RunRow:
    async with get_sessionmaker()() as session:
        row = await session.get(RunRow, run_id)
        assert row is not None
        return row


async def open_screen(run_id: str) -> ScreenRow:
    async with get_sessionmaker()() as session:
        row = await session.scalar(select(ScreenRow).where(ScreenRow.run_id == run_id, ScreenRow.status == "open"))
        assert row is not None, "no open screen"
        return row
