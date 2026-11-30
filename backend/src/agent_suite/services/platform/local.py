"""LocalPlatform: the PlatformClient on local Postgres. Each call opens its own short transaction.

A database error gets one immediate retry. If it fails again the
error goes up and the workflow's failure path takes over.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any, TypeVar

from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_suite.core.clock import get_clock
from agent_suite.core.step_config import get_step_config
from agent_suite.domain.models import (
    Actor,
    Asset,
    AutomationPolicy,
    DeviceStatus,
    EventKind,
    Handoff,
    KbDocument,
    KnownIssue,
    RelatedTicket,
    SearchResult,
    SlaTarget,
    Store,
    Ticket,
)
from agent_suite.services.platform import actions, data, devices, knowledge
from agent_suite.services.platform.embeddings import get_embedder

log = logging.getLogger(__name__)
T = TypeVar("T")


class LocalPlatform:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], kb_dirs: list[Any]) -> None:
        self._sessionmaker = sessionmaker
        self._kb_dirs = kb_dirs

    async def _run(self, work: Callable[[AsyncSession], Awaitable[T]]) -> T:
        for attempt in (1, 2):
            session = self._sessionmaker()
            try:
                result = await work(session)
                await session.commit()
                return result
            except (OperationalError, DBAPIError) as exc:
                await session.rollback()
                if attempt == 2:
                    raise
                log.warning("Database error in the platform stand-in, retrying once: %s", type(exc).__name__)
            except BaseException:
                await session.rollback()
                raise
            finally:
                await session.close()
        raise RuntimeError("unreachable")

    # --- Knowledge ----------------------------------------------------------------------------

    async def search_knowledge(self, query: str, device_family: str, doc_types: list[str], top_k: int) -> SearchResult:
        settings = get_step_config().retrieval.model_dump()
        embedder = get_embedder()
        return await self._run(
            lambda s: knowledge.search(
                s,
                query=query,
                device_family=device_family,
                doc_types=doc_types,
                top_k=top_k,
                embedder=embedder,
                settings=settings,
            )
        )

    async def get_document(self, doc_id: str) -> KbDocument | None:
        return await self._run(lambda s: knowledge.get_document(s, doc_id))

    async def reindex_knowledge(self) -> dict[str, int]:
        min_words = get_step_config().retrieval.min_chunk_words
        report = await self._run(lambda s: knowledge.reindex(s, self._kb_dirs, get_embedder(), min_words))
        return {
            "indexed": report.indexed,
            "unchanged": report.unchanged,
            "removed": report.removed,
            "chunks": report.chunks,
            "too_long": report.too_long,
            "keyword_only": int(report.keyword_only),
        }

    # --- Data ---------------------------------------------------------------------------------

    async def create_ticket(self, ticket: Ticket) -> str:
        now = get_clock().now()
        return await self._run(lambda s: data.create_ticket(s, ticket, now))

    async def get_ticket(self, ticket_id: str) -> Ticket | None:
        return await self._run(lambda s: data.get_ticket(s, ticket_id))

    async def find_related_tickets(
        self, store_id: str, asset_id: str, before: datetime | None, days: int, exclude: str = ""
    ) -> list[RelatedTicket]:
        return await self._run(lambda s: data.find_related_tickets(s, store_id, asset_id, before, days, exclude))

    async def get_store(self, store_id: str) -> Store | None:
        return await self._run(lambda s: data.get_store(s, store_id))

    async def get_asset(self, asset_id: str) -> Asset | None:
        return await self._run(lambda s: data.get_asset(s, asset_id))

    async def list_store_assets(self, store_id: str) -> list[Asset]:
        return await self._run(lambda s: data.list_store_assets(s, store_id))

    async def get_sla(self, priority: str, category: str) -> SlaTarget | None:
        return await self._run(lambda s: data.get_sla(s, priority, category))

    async def get_known_issues(self, system: str, version: str) -> list[KnownIssue]:
        return await self._run(lambda s: data.get_known_issues(s, system, version))

    async def known_system_names(self) -> set[str]:
        return await self._run(data.known_system_names)

    async def get_device_status(self, asset_id: str, enabled: bool) -> DeviceStatus:
        now = get_clock().now()
        return await self._run(lambda s: devices.get_device_status(s, asset_id, now, enabled))

    async def get_automation_policy(self, automation: str, asset_type: str) -> AutomationPolicy | None:
        return await self._run(lambda s: actions.get_automation_policy(s, automation, asset_type))

    # --- Actions for the agent's Act step -------------------------------------------------------

    async def post_comment(self, ticket_id: str, actor: str, text: str, key: str | None) -> dict[str, Any]:
        return await self._run(lambda s: actions.post_comment(s, ticket_id, actor, text, key))

    async def update_ticket(
        self, ticket_id: str, fields: dict[str, Any], actor: str, key: str | None
    ) -> dict[str, Any]:
        return await self._run(lambda s: actions.update_ticket(s, ticket_id, fields, actor, key))

    async def hand_to_l1(self, ticket_id: str, run_id: str, package: dict[str, Any], key: str | None) -> dict[str, Any]:
        return await self._run(lambda s: actions.hand_to_l1(s, ticket_id, run_id, package, key))

    async def request_approval(
        self,
        *,
        run_id: str,
        ticket_id: str,
        kind: str,
        requested_from: str,
        policy_ref: str,
        reason: str,
        payload: dict[str, Any],
        expires_at: datetime | None,
        key: str | None,
    ) -> dict[str, Any]:
        return await self._run(
            lambda s: actions.request_approval(
                s,
                run_id=run_id,
                ticket_id=ticket_id,
                kind=kind,
                requested_from=requested_from,
                policy_ref=policy_ref,
                reason=reason,
                payload=payload,
                expires_at=expires_at,
                key=key,
            )
        )

    async def decide_approval(self, approval_id: str, status: str, decided_by: str) -> dict[str, Any]:
        now = get_clock().now()
        return await self._run(lambda s: actions.decide_approval(s, approval_id, status, decided_by, now))

    async def run_automation(
        self,
        *,
        automation: str,
        target_asset_id: str,
        printer_asset_id: str,
        approval_id: str,
        run_id: str,
        ticket_id: str,
        key: str | None,
    ) -> dict[str, Any]:
        now = get_clock().now()
        attempts = get_step_config().limits.automation_attempts
        return await self._run(
            lambda s: actions.run_automation(
                s,
                automation=automation,
                target_asset_id=target_asset_id,
                printer_asset_id=printer_asset_id,
                approval_id=approval_id,
                run_id=run_id,
                ticket_id=ticket_id,
                now=now,
                max_attempts=attempts,
                key=key,
            )
        )

    # --- Actions for L1 and L2 people ---------------------------------------------------------

    async def confirm_closure(self, ticket_id: str, note: str) -> None:
        await self._run(
            lambda s: actions.set_ticket_status(
                s,
                ticket_id,
                "closed",
                "L1",
                Actor.L1_AGENT.value,
                EventKind.CLOSURE,
                note or "L1 confirmed the closure.",
            )
        )

    async def reopen(self, ticket_id: str, note: str) -> None:
        await self._run(
            lambda s: actions.set_ticket_status(
                s,
                ticket_id,
                "with_l1",
                "L1",
                Actor.L1_AGENT.value,
                EventKind.STATUS_CHANGE,
                note or "L1 reopened the ticket.",
            )
        )

    async def resolve(self, ticket_id: str, note: str) -> None:
        await self._run(
            lambda s: actions.set_ticket_status(
                s, ticket_id, "closed", "L1", Actor.L1_AGENT.value, EventKind.CLOSURE, note or "L1 resolved the ticket."
            )
        )

    async def has_handoff(self, ticket_id: str) -> bool:
        return await self._run(lambda s: actions.has_handoff(s, ticket_id))

    async def save_l1_handoff(self, ticket_id: str, run_id: str, handoff: Handoff) -> None:
        await self._run(lambda s: actions.update_handoff_by_l1(s, ticket_id, run_id, handoff))

    async def escalate_to_l2(self, ticket_id: str, note: str) -> None:
        now = get_clock().now()
        await self._run(lambda s: actions.escalate_to_l2(s, ticket_id, now, note or "L1 escalated to L2."))

    async def route_out(self, ticket_id: str, note: str) -> None:
        await self._run(
            lambda s: actions.set_ticket_status(
                s,
                ticket_id,
                "routed_out",
                "L1",
                Actor.L1_AGENT.value,
                EventKind.STATUS_CHANGE,
                note or "L1 routed the ticket out.",
            )
        )

    async def report_back(self, ticket_id: str, outcome: str, note: str) -> None:
        await self._run(lambda s: actions.report_back(s, ticket_id, outcome, note))
