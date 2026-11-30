"""Tool permissions per step, store-level access, and what a model may see of the ticket."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from agent_suite.db.models import ToolCallRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.exceptions import ToolNotAllowedError
from agent_suite.engine.tools.registry import PERMISSIONS, ToolContext, ToolGateway
from agent_suite.services.platform.local import LocalPlatform
from tests.helpers import insert_ticket, new_id


def _gateway(platform: LocalPlatform, run_id: str, ticket_id: str = "INC-00316", store: str = "SW-0048") -> ToolGateway:
    context = ToolContext(
        run_id=run_id, ticket_id=ticket_id, store_id=store, hide_history=True, device_status_enabled=True
    )
    return ToolGateway(platform, get_sessionmaker(), context)


async def _calls(run_id: str) -> list[ToolCallRow]:
    async with get_sessionmaker()() as session:
        return list(await session.scalars(select(ToolCallRow).where(ToolCallRow.run_id == run_id)))


async def test_understand_may_not_search_knowledge_and_the_refusal_is_recorded(platform: LocalPlatform) -> None:
    run_id = new_id("RUN")
    gateway = _gateway(platform, run_id)
    with pytest.raises(ToolNotAllowedError):
        await gateway.call("understand", "search_knowledge", {"query": "printer offline"})
    calls = await _calls(run_id)
    assert len(calls) == 1
    assert calls[0].tool == "search_knowledge"
    assert calls[0].allowed is False


async def test_write_and_check_have_no_tools(platform: LocalPlatform) -> None:
    assert PERMISSIONS["write"] == frozenset()
    assert PERMISSIONS["check"] == frozenset()
    gateway = _gateway(platform, new_id("RUN"))
    for caller in ("write", "check"):
        with pytest.raises(ToolNotAllowedError):
            await gateway.call(caller, "get_store", {})


async def test_no_step_can_escalate_or_route_out() -> None:
    for tools in PERMISSIONS.values():
        assert not {"escalate_to_l2", "route_out", "confirm_closure"} & tools


async def test_allowed_call_is_recorded(platform: LocalPlatform) -> None:
    run_id = new_id("RUN")
    store = await _gateway(platform, run_id).call("understand", "get_store", {})
    assert store.store_id == "SW-0048"
    calls = await _calls(run_id)
    assert [(c.tool, c.allowed) for c in calls] == [("get_store", True)]


async def test_another_stores_asset_gives_no_details(platform: LocalPlatform) -> None:
    gateway = _gateway(platform, new_id("RUN"))
    view = await gateway.call("understand", "get_asset", {"asset_id": "PRN-0111-P1"})
    assert view == {"asset_id": "PRN-0111-P1", "exists": True, "belongs_to_ticket_store": False}
    status = await gateway.call("understand", "get_device_status", {"asset_id": "PRN-0111-P1"})
    assert status["available"] is False


async def test_model_sees_only_allowed_ticket_fields(platform: LocalPlatform) -> None:
    ticket_id = await insert_ticket(
        description="Printer dead. Call me on +91-98765-43210 or mail sam@example.com",
        escalation_flag=True,
        resolution_notes="Replaced by L2",
    )
    gateway = _gateway(platform, new_id("RUN"), ticket_id=ticket_id)
    view = await gateway.call("understand", "get_ticket", {})
    for hidden in ("escalation_flag", "resolution_notes", "status", "submitted_by", "contact_phone", "ticket_history"):
        assert hidden not in view
    assert "98765" not in view["description"]
    assert "sam@example.com" not in view["description"]


async def test_history_shown_only_when_not_hidden(platform: LocalPlatform) -> None:
    context = ToolContext(
        run_id=new_id("RUN"), ticket_id="INC-00005", store_id="", hide_history=False, device_status_enabled=False
    )
    ticket = await platform.get_ticket("INC-00005")
    assert ticket is not None
    context.store_id = ticket.store_id
    gateway = ToolGateway(platform, get_sessionmaker(), context)
    view = await gateway.call("understand", "get_ticket", {})
    assert "ticket_history" in view


async def test_earlier_ticket_of_same_store_comes_with_notes_but_no_name(platform: LocalPlatform) -> None:
    earlier = await insert_ticket(resolution_notes="Restarted the spooler, fixed.", submitted_by="Private Name")
    gateway = _gateway(platform, new_id("RUN"))
    view = await gateway.call("understand", "get_ticket", {"ticket_id": earlier})
    assert view["resolution_notes"] == "Restarted the spooler, fixed."
    assert "submitted_by" not in view and "contact_phone" not in view


async def test_ticket_of_another_store_only_says_it_exists(platform: LocalPlatform) -> None:
    other = await insert_ticket(store_id="SW-0111", asset_id="PRN-0111-P1")
    view = await _gateway(platform, new_id("RUN")).call("understand", "get_ticket", {"ticket_id": other})
    assert view == {"ticket_id": other, "exists": True, "belongs_to_ticket_store": False}
