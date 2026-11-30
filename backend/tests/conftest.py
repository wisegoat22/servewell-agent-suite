"""Test setup. Tests run against a separate database, agent_suite_test, migrated and loaded once per session.

No test makes a paid model call: model steps use scripted responses or injected failures, and search uses a
hashing embedder instead of the real model.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parents[1]
_ROOT = _BACKEND.parent
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://agent:agent@localhost:5433/agent_suite_test"
)
os.environ.setdefault("DATA_DIR", str(_ROOT / "data"))
os.environ.setdefault("DOCS_DIR", str(_ROOT / "data" / "runtime" / "test-docs"))
os.environ.setdefault("CONFIG_DIR", str(_BACKEND / "configs"))
os.environ["APP_ENV"] = "dev"
os.environ["LLM_MODE"] = "live"
os.environ["ANTHROPIC_API_KEY"] = ""

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from agent_suite.config import get_settings  # noqa: E402
from agent_suite.db.loader import load_all  # noqa: E402
from agent_suite.db.session import get_sessionmaker, get_sync_engine  # noqa: E402
from agent_suite.services.platform import knowledge  # noqa: E402
from agent_suite.services.platform.embeddings import HashingEmbedder, set_embedder  # noqa: E402
from agent_suite.services.platform.local import LocalPlatform  # noqa: E402

TEST_KB_EXTRA = _ROOT / "data" / "runtime" / "test-kb-extra"


def _reset_schema() -> None:
    engine = create_engine(os.environ["DATABASE_URL"])  # plain engine: the vector type does not exist yet
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    engine.dispose()
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    command.upgrade(config, "head")


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    settings = get_settings()
    if not (settings.pack_dir / "kb" / "runbooks" / "printer-offline.md").exists():
        pytest.exit("The data pack is not unpacked into data/pack. Run make setup first.")
    _reset_schema()
    load_all(get_sync_engine(), settings.pack_dir, settings.seeds_dir)
    set_embedder(HashingEmbedder())
    TEST_KB_EXTRA.mkdir(parents=True, exist_ok=True)
    for stale in TEST_KB_EXTRA.glob("*.md"):
        stale.unlink()
    yield


@pytest.fixture(scope="session")
def kb_dirs(database: None) -> list[Path]:
    return [get_settings().pack_dir / "kb", TEST_KB_EXTRA]


@pytest.fixture(scope="session")
async def indexed(kb_dirs: list[Path]) -> None:
    async with get_sessionmaker()() as session:
        await knowledge.reindex(session, kb_dirs, HashingEmbedder(), min_words=60)
        await session.commit()


@pytest.fixture(scope="session")
async def platform(kb_dirs: list[Path]) -> LocalPlatform:
    return LocalPlatform(get_sessionmaker(), kb_dirs)


@pytest.fixture(scope="session")
def event_loop_policy() -> asyncio.AbstractEventLoopPolicy:
    return asyncio.DefaultEventLoopPolicy()


@pytest.fixture
async def api(platform: LocalPlatform) -> AsyncIterator[object]:
    from httpx import ASGITransport, AsyncClient

    from agent_suite.main import create_app

    app = create_app()
    app.state.platform = platform
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.fixture(scope="session")
async def checkpointer(database: None) -> AsyncIterator[object]:
    from agent_suite.engine.runner import open_checkpointer

    async with open_checkpointer(os.environ["DATABASE_URL"]) as saver:
        yield saver
