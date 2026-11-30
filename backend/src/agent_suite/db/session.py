"""Database engines and sessions. One async engine for the app, one sync engine for scripts."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Any

from pgvector.psycopg import register_vector, register_vector_async
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from agent_suite.config import get_settings


def _register_vector_sync(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _connect(dbapi_connection: Any, _: Any) -> None:
        register_vector(dbapi_connection)


def _register_vector_async(engine: AsyncEngine) -> None:
    @event.listens_for(engine.sync_engine, "connect")
    def _connect(dbapi_connection: Any, _: Any) -> None:
        dbapi_connection.run_async(register_vector_async)


@lru_cache(maxsize=4)
def get_async_engine(url: str | None = None) -> AsyncEngine:
    engine = create_async_engine(url or get_settings().database_url, pool_size=10, max_overflow=10, pool_pre_ping=True)
    _register_vector_async(engine)
    return engine


@lru_cache(maxsize=4)
def get_sync_engine(url: str | None = None) -> Engine:
    engine = create_engine(url or get_settings().database_url, pool_pre_ping=True)
    _register_vector_sync(engine)
    return engine


@lru_cache(maxsize=4)
def get_sessionmaker(url: str | None = None) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_async_engine(url), expire_on_commit=False)


@asynccontextmanager
async def session_scope(url: str | None = None) -> AsyncIterator[AsyncSession]:
    """A session that commits on success and rolls back on error."""
    session = get_sessionmaker(url)()
    try:
        yield session
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
    finally:
        await session.close()
