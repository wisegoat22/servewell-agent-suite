"""The only way the workflow reaches knowledge, data and actions.

LocalPlatform implements it on local Postgres. Moving to the real phData Intelligence Platform means
writing one new class with these methods: search and documents map to its retrieval block, the data
methods to its structured IT data, and the actions to its tooling endpoints.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from agent_suite.domain.models import (
    Asset,
    AutomationPolicy,
    DeviceStatus,
    Handoff,
    KbDocument,
    KnownIssue,
    RelatedTicket,
    SearchResult,
    SlaTarget,
    Store,
    Ticket,
)


class PlatformClient(Protocol):
    # Knowledge
    async def search_knowledge(
        self, query: str, device_family: str, doc_types: list[str], top_k: int
    ) -> SearchResult: ...

    async def get_document(self, doc_id: str) -> KbDocument | None: ...

    async def reindex_knowledge(self) -> dict[str, int]: ...

    # Data
    async def create_ticket(self, ticket: Ticket) -> str: ...

    async def get_ticket(self, ticket_id: str) -> Ticket | None: ...

    async def find_related_tickets(
        self, store_id: str, asset_id: str, before: datetime | None, days: int, exclude: str = ""
    ) -> list[RelatedTicket]: ...

    async def get_store(self, store_id: str) -> Store | None: ...

    async def get_asset(self, asset_id: str) -> Asset | None: ...

    async def list_store_assets(self, store_id: str) -> list[Asset]: ...

    async def get_sla(self, priority: str, category: str) -> SlaTarget | None: ...

    async def get_known_issues(self, system: str, version: str) -> list[KnownIssue]: ...

    async def known_system_names(self) -> set[str]: ...

    async def get_device_status(self, asset_id: str, enabled: bool) -> DeviceStatus: ...

    async def get_automation_policy(self, automation: str, asset_type: str) -> AutomationPolicy | None: ...

    # Actions the agent's Act step may call
    async def post_comment(self, ticket_id: str, actor: str, text: str, key: str | None) -> dict[str, Any]: ...

    async def update_ticket(
        self, ticket_id: str, fields: dict[str, Any], actor: str, key: str | None
    ) -> dict[str, Any]: ...

    async def hand_to_l1(
        self, ticket_id: str, run_id: str, package: dict[str, Any], key: str | None
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    async def decide_approval(self, approval_id: str, status: str, decided_by: str) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    # Actions only an L1 person may take (from L1's screen), and L2's report
    async def confirm_closure(self, ticket_id: str, note: str) -> None: ...

    async def reopen(self, ticket_id: str, note: str) -> None: ...

    async def resolve(self, ticket_id: str, note: str) -> None: ...

    async def has_handoff(self, ticket_id: str) -> bool: ...

    async def save_l1_handoff(self, ticket_id: str, run_id: str, handoff: Handoff) -> None: ...

    async def escalate_to_l2(self, ticket_id: str, note: str) -> None: ...

    async def route_out(self, ticket_id: str, note: str) -> None: ...

    async def report_back(self, ticket_id: str, outcome: str, note: str) -> None: ...
