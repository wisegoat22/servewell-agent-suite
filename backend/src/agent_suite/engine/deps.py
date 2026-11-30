"""What every workflow node receives besides the state: the services for this stretch of the run.

It travels as LangGraph's run-scoped context, so it is never saved in a checkpoint.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_suite.config import Settings
from agent_suite.core.clock import Clock
from agent_suite.core.step_config import StepConfig
from agent_suite.engine.events import StepRecorder
from agent_suite.engine.tools.registry import ToolContext, ToolGateway
from agent_suite.services.llm_gateway import CallBudget, LlmGateway, RetryNotice, StepMeter
from agent_suite.services.platform.client import PlatformClient


@dataclass
class RunDeps:
    platform: PlatformClient
    gateway: LlmGateway
    sessionmaker: async_sessionmaker[AsyncSession]
    clock: Clock
    recorder: StepRecorder
    config: StepConfig
    settings: Settings
    stretch_started: float
    purpose: str = "demo"
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    on_retry_wait: Callable[[RetryNotice | None], Awaitable[None]] | None = None

    def tools(self, context: ToolContext) -> ToolGateway:
        return ToolGateway(self.platform, self.sessionmaker, context)

    def budget(
        self, run_id: str, settings_name: str, meter: StepMeter, started_monotonic: float | None = None
    ) -> CallBudget:
        step = self.config.step(settings_name)
        start = started_monotonic if started_monotonic is not None else self.clock.monotonic()
        return CallBudget(
            run_id=run_id,
            purpose=self.purpose,
            step_deadline=start + step.step_timeout_seconds,
            stretch_deadline=self.stretch_started + self.config.limits.stretch_timeout_seconds,
            meter=meter,
            cancel_event=self.cancel_event,
            on_retry_wait=self.on_retry_wait,
        )
