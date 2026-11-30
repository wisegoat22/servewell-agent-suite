"""Who may call what, and the one gateway every tool call goes through.

A call outside the map is refused, stored in tool_calls with allowed false, and raised as an error.
Store-level access is enforced here too: the agent works for the ticket's store, so another store's
assets, devices and tickets are not readable beyond the fact that they exist and belong elsewhere.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_suite.core.security import mask_contacts
from agent_suite.domain.exceptions import ToolNotAllowedError
from agent_suite.engine.views import model_ticket_view
from agent_suite.services.audit import record_tool_call
from agent_suite.services.platform.client import PlatformClient

DATA_READ_TOOLS = frozenset(
    {
        "get_ticket",
        "find_related_tickets",
        "get_store",
        "get_asset",
        "list_store_assets",
        "get_sla",
        "get_known_issues",
        "get_device_status",
    }
)
KNOWLEDGE_TOOLS = frozenset({"search_knowledge", "get_document"})
ACTION_TOOLS = frozenset(
    {"post_comment", "update_ticket", "hand_to_l1", "request_approval", "decide_approval", "run_automation"}
)

# Who may call what. Write and Check have no tools. Only an L1 person escalates to L2 or routes a ticket
# out, so no step has those tools.
PERMISSIONS: dict[str, frozenset[str]] = {
    "lookups": DATA_READ_TOOLS,
    "understand": DATA_READ_TOOLS | {"ask_store_manager"},
    "diagnose": frozenset(
        {"get_ticket", "find_related_tickets", "get_known_issues", "get_device_status"} | KNOWLEDGE_TOOLS
    ),
    "decide": frozenset({"get_automation_policy"}),
    "write": frozenset(),
    "check": frozenset(),
    "grounding": frozenset({"get_document"}),
    "act": frozenset({"get_device_status", "get_automation_policy"}) | ACTION_TOOLS,
    "failure": DATA_READ_TOOLS | {"search_knowledge"} | frozenset({"hand_to_l1", "post_comment"}),
}


def allowed_tools(caller: str) -> frozenset[str]:
    return PERMISSIONS.get(caller, frozenset())


@dataclass
class ToolContext:
    run_id: str
    ticket_id: str
    store_id: str
    hide_history: bool
    device_status_enabled: bool
    ticket_opened_at: datetime | None = None
    device_family: str = ""


def _summary(result: Any) -> str:
    if result is None:
        return "none"
    if isinstance(result, BaseModel):
        payload: Any = result.model_dump(mode="json")
    elif isinstance(result, list):
        return f"{len(result)} item(s)"
    else:
        payload = result
    return json.dumps(payload, default=str)[:300]


class ToolGateway:
    """Runs a tool for a step after checking the permission map, and records the call."""

    def __init__(self, platform: PlatformClient, sessionmaker: async_sessionmaker[AsyncSession], context: ToolContext):
        self.platform = platform
        self._sessionmaker = sessionmaker
        self.context = context

    async def _record(
        self, step: str, tool: str, arguments: dict[str, Any], summary: str, allowed: bool, ms: int
    ) -> None:
        async with self._sessionmaker() as session:
            await record_tool_call(
                session,
                run_id=self.context.run_id,
                step=step,
                tool=tool,
                arguments=arguments,
                result_summary=summary,
                allowed=allowed,
                duration_ms=ms,
            )
            await session.commit()

    async def check(self, caller: str, tool: str, arguments: dict[str, Any]) -> None:
        if tool not in allowed_tools(caller):
            await self._record(caller, tool, arguments, f"refused: {caller} may not call {tool}", False, 0)
            raise ToolNotAllowedError(f"The {caller} step may not call {tool}.")

    async def call(self, caller: str, tool: str, arguments: dict[str, Any]) -> Any:
        await self.check(caller, tool, arguments)
        started = time.monotonic()
        result = await self._dispatch(tool, arguments)
        await self._record(caller, tool, arguments, _summary(result), True, int((time.monotonic() - started) * 1000))
        return result

    async def record_external(self, caller: str, tool: str, arguments: dict[str, Any], summary: str) -> None:
        """Record a tool call that is not a platform function, such as the ask tool."""
        await self.check(caller, tool, arguments)
        await self._record(caller, tool, arguments, summary, True, 0)

    # --- the scoped implementations --------------------------------------------------------------

    async def _dispatch(self, tool: str, a: dict[str, Any]) -> Any:
        ctx = self.context
        p = self.platform
        if tool == "get_ticket":
            return await self._ticket_view(str(a.get("ticket_id") or ctx.ticket_id))
        if tool == "find_related_tickets":
            return await p.find_related_tickets(
                ctx.store_id,
                str(a.get("asset_id", "")),
                ctx.ticket_opened_at,
                int(a.get("days", 30)),
                exclude=ctx.ticket_id,
            )
        if tool == "get_store":
            return await p.get_store(ctx.store_id)
        if tool == "get_asset":
            return await self._asset_view(str(a["asset_id"]))
        if tool == "list_store_assets":
            return await p.list_store_assets(ctx.store_id)
        if tool == "get_sla":
            return await p.get_sla(str(a["priority"]), str(a["category"]))
        if tool == "get_known_issues":
            return await p.get_known_issues(str(a["system"]), str(a.get("version", "")))
        if tool == "get_device_status":
            asset = await p.get_asset(str(a["asset_id"]))
            if asset is None or asset.store_id != ctx.store_id:
                return {"asset_id": a["asset_id"], "available": False, "note": "Not an asset of this ticket's store."}
            return await p.get_device_status(asset.asset_id, ctx.device_status_enabled)
        if tool == "get_automation_policy":
            return await p.get_automation_policy(str(a["automation"]), str(a["asset_type"]))
        if tool == "search_knowledge":
            return await p.search_knowledge(
                str(a["query"]),
                str(a.get("device_family") or ctx.device_family),
                list(a.get("doc_types", [])),
                int(a.get("top_k", 5)),
            )
        if tool == "get_document":
            return await p.get_document(str(a["doc_id"]))
        raise ToolNotAllowedError(f"Unknown tool {tool}.")

    async def _asset_view(self, asset_id: str) -> Any:
        asset = await self.platform.get_asset(asset_id)
        if asset is None:
            return {"asset_id": asset_id, "exists": False}
        if asset.store_id != self.context.store_id:
            return {"asset_id": asset_id, "exists": True, "belongs_to_ticket_store": False}
        return asset

    async def _ticket_view(self, ticket_id: str) -> dict[str, Any]:
        """The ticket being run: only the fields a model may see. An earlier ticket of the same store: its
        notes as L1 would read them, without name and phone. Another store's ticket: only that it exists."""
        ctx = self.context
        ticket = await self.platform.get_ticket(ticket_id)
        if ticket is None:
            return {"ticket_id": ticket_id, "exists": False}
        if ticket.store_id != ctx.store_id:
            return {"ticket_id": ticket_id, "exists": True, "belongs_to_ticket_store": False}
        if ticket_id == ctx.ticket_id:
            return model_ticket_view(ticket, ctx.hide_history)
        data = ticket.model_dump(mode="json")
        return {
            "ticket_id": ticket.ticket_id,
            "date_opened": data["date_opened"],
            "subject": mask_contacts(ticket.subject),
            "category": ticket.category,
            "subcategory": ticket.subcategory,
            "asset_id": ticket.asset_id,
            "description": mask_contacts(ticket.description),
            "resolution_notes": mask_contacts(ticket.resolution_notes or ""),
            "status": ticket.status,
            "ticket_history": [{**entry, "note": mask_contacts(entry["note"])} for entry in data["ticket_history"]],
        }
