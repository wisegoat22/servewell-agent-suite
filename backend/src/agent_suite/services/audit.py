"""The audit trail: policy changes, guardrail hits and people's decisions, in one table."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from agent_suite.core.security import mask_contacts
from agent_suite.db.models import AuditRow, ToolCallRow


async def audit(
    session: AsyncSession,
    *,
    category: str,
    kind: str,
    actor_role: str,
    run_id: str | None = None,
    ticket_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditRow(
            category=category,
            kind=kind,
            actor_role=actor_role,
            run_id=run_id,
            ticket_id=ticket_id,
            detail=detail or {},
        )
    )
    await session.flush()


async def record_tool_call(
    session: AsyncSession,
    *,
    run_id: str | None,
    step: str,
    tool: str,
    arguments: dict[str, Any],
    result_summary: str,
    allowed: bool,
    duration_ms: int,
) -> None:
    session.add(
        ToolCallRow(
            run_id=run_id,
            step=step,
            tool=tool,
            arguments={k: mask_contacts(v) if isinstance(v, str) else v for k, v in arguments.items()},
            result_summary=mask_contacts(result_summary)[:500],
            allowed=allowed,
            duration_ms=duration_ms,
        )
    )
    await session.flush()
