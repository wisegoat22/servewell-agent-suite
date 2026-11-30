"""FastAPI application: startup, shutdown and the routers."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from agent_suite.api.errors import install_error_handlers
from agent_suite.api.v1 import assistant, health, l1, platform, review, runs, tickets
from agent_suite.config import get_settings
from agent_suite.core.clock import get_clock
from agent_suite.core.logging import configure_logging
from agent_suite.core.step_config import get_step_config
from agent_suite.db.session import get_sessionmaker
from agent_suite.engine.events import EventBus
from agent_suite.engine.runner import WorkflowRunner, open_checkpointer
from agent_suite.services.llm_gateway import LlmGateway
from agent_suite.services.platform.embeddings import get_embedder
from agent_suite.services.platform.local import LocalPlatform

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    config = get_step_config()  # fails fast on a bad steps.yaml, including effort above the ceiling
    sessionmaker = get_sessionmaker()
    clock = get_clock()
    platform = LocalPlatform(sessionmaker, settings.kb_dirs)
    app.state.platform = platform
    await asyncio.to_thread(get_embedder)  # load the search model now, so the first search does not wait for it
    async with open_checkpointer(settings.database_url) as checkpointer:
        runner = WorkflowRunner(
            checkpointer=checkpointer,
            platform=platform,
            gateway=LlmGateway(settings=settings, config=config, sessionmaker=sessionmaker, clock=clock),
            sessionmaker=sessionmaker,
            clock=clock,
            bus=EventBus(),
            config=config,
            settings=settings,
        )
        app.state.runner = runner
        recovered = await runner.recover()
        if recovered:
            log.warning("%d run(s) were mid-step at startup; they are shown to L1 as assistant unavailable", recovered)
        runner.start_sweeper()
        try:
            yield
        finally:
            await runner.stop()


def create_app() -> FastAPI:
    app = FastAPI(
        title="ServeWell IT Support Agent Suite",
        version=get_settings().code_version,
        lifespan=lifespan,
    )
    install_error_handlers(app)
    app.include_router(health.router, prefix="/api/v1")
    for router in (tickets.router, runs.router, l1.router, assistant.router, review.router):
        app.include_router(router, prefix="/api/v1")
    app.include_router(platform.router, prefix="/platform")
    return app


app = create_app()
