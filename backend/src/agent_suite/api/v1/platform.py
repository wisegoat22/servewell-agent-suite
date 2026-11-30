"""The platform stand-in's functions as REST routes under /platform, so reviewers can see and call them.

These are the same functions the workflow reaches through PlatformClient. A store manager only sees their
own store. The action routes are for the reviewer, to show how the stand-in behaves.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from agent_suite.api.deps import IdentityDep, PlatformDep
from agent_suite.core.security import mask_contacts
from agent_suite.domain.exceptions import NotFoundError
from agent_suite.domain.models import (
    Asset,
    AutomationPolicy,
    DeviceStatus,
    KbDocument,
    KnownIssue,
    RelatedTicket,
    Role,
    SearchResult,
    SlaTarget,
    Store,
)

router = APIRouter(tags=["platform stand-in"])


# --- Knowledge --------------------------------------------------------------------------------


@router.get("/knowledge/search", response_model=SearchResult)
async def search_knowledge(
    platform: PlatformDep,
    q: str,
    device_family: str = "",
    doc_types: Annotated[list[str] | None, Query()] = None,
    top_k: int = 5,
) -> SearchResult:
    return await platform.search_knowledge(q, device_family, doc_types or [], top_k)


@router.get("/knowledge/documents/{doc_id:path}", response_model=KbDocument)
async def get_document(platform: PlatformDep, doc_id: str) -> KbDocument:
    document = await platform.get_document(doc_id)
    if document is None:
        raise NotFoundError(f"No document {doc_id}.")
    return document


@router.post("/knowledge/reindex")
async def reindex(platform: PlatformDep, identity: IdentityDep) -> dict[str, int]:
    identity.require(Role.REVIEWER)
    return await platform.reindex_knowledge()


# --- Data ---------------------------------------------------------------------------------------


@router.get("/tickets/{ticket_id}")
async def get_ticket(platform: PlatformDep, identity: IdentityDep, ticket_id: str) -> dict[str, Any]:
    ticket = await platform.get_ticket(ticket_id)
    if ticket is None:
        raise NotFoundError(f"No ticket {ticket_id}.")
    identity.require_store(ticket.store_id)
    data = ticket.model_dump(mode="json")
    if identity.role not in (Role.L1, Role.L2, Role.STORE_MANAGER):
        data["contact_phone"] = mask_contacts(data["contact_phone"])
    return data


@router.get("/stores/{store_id}/related-tickets", response_model=list[RelatedTicket])
async def find_related_tickets(
    platform: PlatformDep,
    identity: IdentityDep,
    store_id: str,
    asset_id: str = "",
    before: datetime | None = None,
    days: int = 30,
) -> list[RelatedTicket]:
    identity.require_store(store_id)
    return await platform.find_related_tickets(store_id, asset_id, before, days)


@router.get("/stores/{store_id}", response_model=Store)
async def get_store(platform: PlatformDep, identity: IdentityDep, store_id: str) -> Store:
    identity.require_store(store_id)
    store = await platform.get_store(store_id)
    if store is None:
        raise NotFoundError(f"No store {store_id}.")
    return store


@router.get("/stores/{store_id}/assets", response_model=list[Asset])
async def list_store_assets(platform: PlatformDep, identity: IdentityDep, store_id: str) -> list[Asset]:
    identity.require_store(store_id)
    return await platform.list_store_assets(store_id)


@router.get("/assets/{asset_id}", response_model=Asset)
async def get_asset(platform: PlatformDep, identity: IdentityDep, asset_id: str) -> Asset:
    asset = await platform.get_asset(asset_id)
    if asset is None:
        raise NotFoundError(f"No asset {asset_id}.")
    identity.require_store(asset.store_id)
    return asset


@router.get("/assets/{asset_id}/status", response_model=DeviceStatus)
async def get_device_status(platform: PlatformDep, identity: IdentityDep, asset_id: str) -> DeviceStatus:
    asset = await platform.get_asset(asset_id)
    if asset is None:
        raise NotFoundError(f"No asset {asset_id}.")
    identity.require_store(asset.store_id)
    return await platform.get_device_status(asset_id, enabled=True)


@router.get("/sla", response_model=SlaTarget)
async def get_sla(platform: PlatformDep, priority: str, category: str) -> SlaTarget:
    sla = await platform.get_sla(priority, category)
    if sla is None:
        raise NotFoundError(f"No SLA for {priority} {category}.")
    return sla


@router.get("/known-issues", response_model=list[KnownIssue])
async def get_known_issues(platform: PlatformDep, system: str, version: str = "") -> list[KnownIssue]:
    return await platform.get_known_issues(system, version)


@router.get("/automation-policies/{automation}", response_model=AutomationPolicy)
async def get_automation_policy(platform: PlatformDep, automation: str, asset_type: str) -> AutomationPolicy:
    policy = await platform.get_automation_policy(automation, asset_type)
    if policy is None:
        raise NotFoundError(f"No policy for {automation} on {asset_type}.")
    return policy


# --- Actions --------------------------------------------------------------------------------------


class CommentIn(BaseModel):
    text: str
    key: str | None = None


@router.post("/tickets/{ticket_id}/comments")
async def post_comment(platform: PlatformDep, identity: IdentityDep, ticket_id: str, body: CommentIn) -> dict[str, Any]:
    identity.require(Role.REVIEWER, Role.L1)
    actor = "L1 Agent" if identity.role == Role.L1 else "System"
    return await platform.post_comment(ticket_id, actor, body.text, body.key)


class TicketUpdateIn(BaseModel):
    fields: dict[str, Any]
    key: str | None = None


@router.patch("/tickets/{ticket_id}")
async def update_ticket(
    platform: PlatformDep, identity: IdentityDep, ticket_id: str, body: TicketUpdateIn
) -> dict[str, Any]:
    identity.require(Role.REVIEWER)
    return await platform.update_ticket(ticket_id, body.fields, "System", body.key)
