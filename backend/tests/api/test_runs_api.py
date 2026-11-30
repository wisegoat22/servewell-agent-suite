"""The screens' API with the real runner on scripted model responses: store-level access,
a store manager's journey with a stale answer refused, L1's queue and an action by wait id, and
the assistant switch."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from agent_suite.db.models import HandoffRow, RunRow, ScreenRow, TicketEventRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.engine.runner import WorkflowRunner
from agent_suite.main import create_app
from tests.e2e.harness import make_runner
from tests.e2e.test_session_flows import first_pass
from tests.helpers import insert_ticket, new_id, sent_queries
from tests.plans import StubbedSearch, diagnosis, handover_diagnosis

STORE_48 = {"X-Role": "store_manager", "X-Store-Id": "SW-0048"}
L1 = {"X-Role": "l1"}
L2 = {"X-Role": "l2"}
REVIEWER = {"X-Role": "reviewer"}


class Client:
    def __init__(self, http: AsyncClient, runner: WorkflowRunner) -> None:
        self.http = http
        self.runner = runner

    async def start(self, ticket_id: str, headers: dict[str, str], mode: str = "interactive") -> str:
        response = await self.http.post(f"/api/v1/tickets/{ticket_id}/runs", json={"mode": mode}, headers=headers)
        assert response.status_code == 202, response.text
        run_id: str = response.json()["run_id"]
        await self.runner.wait_idle(run_id)
        return run_id


async def queued_ticket(
    status: str, run_status: str = "", l1_acted: bool = False, handover: dict[str, Any] | None = None
) -> str:
    """A ticket in L1's or L2's queue with an older run and an older handover that must not be the ones used."""
    ticket_id = await insert_ticket(status=status)
    now = datetime.now(UTC)
    old = now - timedelta(days=2)
    async with get_sessionmaker()() as session:
        if run_status:
            for when, state, acted in ((old, "assistant_unavailable", False), (now, run_status, l1_acted)):
                run_id = new_id("RUN")
                session.add(
                    RunRow(
                        run_id=run_id,
                        ticket_id=ticket_id,
                        mode="interactive",
                        status=state,
                        thread_id=run_id,
                        llm_mode="live",
                        started_at=when,
                        l1_acted=acted,
                    )
                )
        if handover is not None:
            for when, data in ((old, {"draft_only": True, "priority": "P4"}), (now, handover)):
                session.add(
                    TicketEventRow(
                        ticket_id=ticket_id, actor="AI Assistant", kind="handover", timestamp=when, data=data
                    )
                )
        await session.commit()
    return ticket_id


@pytest.fixture
async def client_for(checkpointer: Any, indexed: None, kb_dirs: list[Path]) -> AsyncIterator[Any]:
    clients: list[AsyncClient] = []

    async def build(first: Any) -> Client:
        stub = StubbedSearch(get_sessionmaker(), kb_dirs)
        runner = make_runner(checkpointer, stub, first_pass(first))
        app = create_app()
        app.state.platform = stub
        app.state.runner = runner
        http = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        clients.append(http)
        return Client(http, runner)

    yield build
    for http in clients:
        await http.aclose()


async def test_a_store_manager_cannot_touch_another_stores_ticket(client_for: Any) -> None:
    client = await client_for(handover_diagnosis())
    response = await client.http.post("/api/v1/tickets/INC-00162/runs", json={}, headers=STORE_48)
    assert response.status_code == 403
    run_id = await client.start("INC-00162", {"X-Role": "store_manager", "X-Store-Id": "SW-0111"})
    for method, path in (("get", f"/api/v1/runs/{run_id}"), ("get", f"/api/v1/runs/{run_id}/screen")):
        assert (await client.http.request(method.upper(), path, headers=STORE_48)).status_code == 403
    answer = {"screen_id": "x", "action": "need_person"}
    assert (await client.http.post(f"/api/v1/runs/{run_id}/answer", json=answer, headers=STORE_48)).status_code == 403


async def test_store_journey_through_the_api(client_for: Any) -> None:
    client = await client_for(diagnosis())
    created = await client.http.post(
        "/api/v1/tickets",
        json={
            "store_id": "SW-0048",
            "subject": "Printer offline",
            "description": "Receipt printer is offline.",
            "asset_id": "PRN-0048-P1",
            "submitted_by": "Asha",
            "contact_phone": "+91-90000-22222",
        },
        headers=STORE_48,
    )
    assert created.status_code == 201
    run_id = await client.start(created.json()["ticket_id"], STORE_48)
    run = (await client.http.get(f"/api/v1/runs/{run_id}", headers=STORE_48)).json()
    assert run["status"] == "waiting_store" and run["case"] is None and "Finding the right guide" in run["progress"]
    # Each message to the store says who sent it, so the store page can title the latest one.
    assert run["store_messages"] and all(m["author"] == "assistant" and m["text"] for m in run["store_messages"])
    screen = (await client.http.get(f"/api/v1/runs/{run_id}/screen", headers=STORE_48)).json()["screen"]
    assert screen["kind"] == "steps"
    body = {"screen_id": screen["screen_id"], "action": "need_person"}
    assert (await client.http.post(f"/api/v1/runs/{run_id}/answer", json=body, headers=STORE_48)).status_code == 202
    second = await client.http.post(f"/api/v1/runs/{run_id}/answer", json=body, headers=STORE_48)
    assert second.status_code == 409  # a double click cannot move the run twice
    full = (await client.http.get(f"/api/v1/runs/{run_id}", headers=REVIEWER)).json()
    assert full["case"]["decision"]["final_move"] == "guide" and full["numbers"]["cost_usd"] >= 0


async def test_l1_queue_and_an_action_by_wait_id(client_for: Any) -> None:
    client = await client_for(handover_diagnosis())
    ticket_id = await insert_ticket()
    await client.start(ticket_id, STORE_48)
    queue = (await client.http.get("/api/v1/l1/queue", headers=L1)).json()
    assert ticket_id in [item["ticket_id"] for item in queue["groups"]["handed_over"]]
    ticket = (await client.http.get(f"/api/v1/l1/tickets/{ticket_id}", headers=L1)).json()
    assert ticket["wait"]["buttons"] == ["resolve", "escalate", "route_out"]
    assert all("cost_usd" not in step for step in ticket["timeline"])
    stale = await client.http.post(f"/api/v1/l1/tickets/{ticket_id}/resolve", json={"wait_id": "old"}, headers=L1)
    assert stale.status_code == 409
    wait_id = ticket["wait"]["wait_id"]
    done = await client.http.post(f"/api/v1/l1/tickets/{ticket_id}/resolve", json={"wait_id": wait_id}, headers=L1)
    assert done.status_code == 202
    assert (await client.http.get("/api/v1/l1/queue", headers=STORE_48)).status_code == 403


async def test_the_l1_queue_groups_tickets_by_their_newest_run_and_handover(client_for: Any) -> None:
    client = await client_for(handover_diagnosis())
    expected = {
        await queued_ticket("waiting_closure", "waiting_l1", handover={"priority": "P2"}): "waiting_closure",
        await queued_ticket("with_l1", "waiting_l1", handover={"priority": "P2"}): "handed_over",
        await queued_ticket("with_l1", "waiting_l1", handover={"draft_only": True}): "drafts_untested",
        await queued_ticket("escalated", "waiting_l2", handover={"priority": "P2"}): "escalated",
        await queued_ticket("with_l1", "assistant_unavailable", handover={}): "assistant_unavailable",
        await queued_ticket("with_l1", "waiting_l1", handover={"assistant_unavailable": True}): "assistant_unavailable",
        await queued_ticket(
            "with_l1", "waiting_l1", l1_acted=True, handover={"assistant_unavailable": True}
        ): "handed_over",
        await queued_ticket("with_l1"): "handed_over",  # no run and no handover yet
    }
    closed = await queued_ticket("closed", "completed", handover={})
    groups = (await client.http.get("/api/v1/l1/queue", headers=L1)).json()["groups"]
    found = {item["ticket_id"]: group for group, items in groups.items() for item in items}
    assert {ticket_id: found.get(ticket_id) for ticket_id in expected} == expected
    assert closed not in found
    items = {item["ticket_id"]: item for items in groups.values() for item in items}
    first, *_, bare = expected
    assert items[first]["priority"] == "P2" and items[first]["run_id"]  # from the newest handover, not the old P4
    assert items[bare]["priority"] == "P3" and items[bare]["run_id"] == "" and items[bare]["updated_at"]


async def test_a_queue_is_one_query_however_many_tickets_it_holds(client_for: Any) -> None:
    client = await client_for(handover_diagnosis())
    for _ in range(3):
        await queued_ticket("with_l1", "waiting_l1", handover={})
        await queued_ticket("escalated", "waiting_l2", handover={})
    for path, headers in (("/api/v1/l1/queue", L1), ("/api/v1/l2/queue", L2)):
        with sent_queries() as sent:
            assert (await client.http.get(path, headers=headers)).status_code == 200
        assert len(sent) == 1, (path, len(sent))


async def test_the_l2_queue_has_the_open_wait_and_the_newest_handoff(client_for: Any) -> None:
    client = await client_for(handover_diagnosis())
    ticket_id = await queued_ticket("escalated", "waiting_l2", handover={})
    bare = await queued_ticket("escalated")
    async with get_sessionmaker()() as session:
        run_id = await session.scalar(
            select(RunRow.run_id).where(RunRow.ticket_id == ticket_id, RunRow.status == "waiting_l2")
        )
        for summary in ("First", "Changed by L1"):
            session.add(HandoffRow(run_id=run_id, ticket_id=ticket_id, summary=summary))
            await session.flush()
        for status, audience, screen_id in (
            ("answered", "l2", "old"),
            ("open", "l1", "for-l1"),
            ("open", "l2", "for-l2"),
        ):
            session.add(
                ScreenRow(
                    screen_id=f"{ticket_id}-{screen_id}", run_id=run_id, audience=audience, kind="wait", status=status
                )
            )
        await session.commit()
    items = {item["ticket_id"]: item for item in (await client.http.get("/api/v1/l2/queue", headers=L2)).json()}
    assert items[ticket_id]["wait_id"] == f"{ticket_id}-for-l2"
    assert items[ticket_id]["handoff"]["summary"] == "Changed by L1"
    assert items[bare]["wait_id"] == "" and items[bare]["handoff"] is None


async def test_notes_between_l1_and_l2_never_reach_the_store_page(client_for: Any) -> None:
    client = await client_for(handover_diagnosis())
    ticket_id = await insert_ticket()
    run_id = await client.start(ticket_id, STORE_48)
    path = f"/api/v1/runs/{run_id}"
    before = (await client.http.get(path, headers=STORE_48)).json()["store_messages"]
    assert before and before[-1]["author"] == "assistant"

    handoff = {
        "asset_id": "PRN-0048-P1",
        "error_text": "Changed by L1",
        "steps_tried": ["Restarted the printer"],
        "store_impact": "One counter",
        "summary": "Changed by L1",
        "recommendation": "Changed by L1",
    }
    edited = await client.http.post(f"/api/v1/l1/tickets/{ticket_id}/handoff", json=handoff, headers=L1)
    assert edited.status_code == 200
    wait_id = (await client.http.get(f"/api/v1/l1/tickets/{ticket_id}", headers=L1)).json()["wait"]["wait_id"]
    sent = await client.http.post(f"/api/v1/l1/tickets/{ticket_id}/escalate", json={"wait_id": wait_id}, headers=L1)
    assert sent.status_code == 202
    await client.runner.wait_idle(run_id)
    queue = (await client.http.get("/api/v1/l2/queue", headers=L2)).json()
    l2_item = next(item for item in queue if item["ticket_id"] == ticket_id)
    assert {k: l2_item["handoff"][k] for k in handoff} == handoff  # L2 gets what L1 sent, not what code built
    report = {"wait_id": l2_item["wait_id"], "outcome": "fixed", "note": "Replaced the cable."}
    back = await client.http.post(f"/api/v1/l2/tickets/{ticket_id}/report", json=report, headers=L2)
    assert back.status_code == 202
    await client.runner.wait_idle(run_id)

    assert (await client.http.get(path, headers=STORE_48)).json()["store_messages"] == before
    events = (await client.http.get(f"/api/v1/l1/tickets/{ticket_id}", headers=L1)).json()["events"]
    notes = [e["note"] for e in events if e["kind"] == "internal_note"]
    assert notes == ["L1 changed the handoff.", "L2 report: fixed. Replaced the cable."]  # L1 still reads both


async def test_the_assistant_switch_turns_the_model_off_and_on(client_for: Any) -> None:
    client = await client_for(handover_diagnosis())
    off = await client.http.post("/api/v1/demo/assistant", json={"down": True}, headers=REVIEWER)
    assert off.json()["status"] == "down"
    assert (await client.http.get("/api/v1/assistant/health")).json()["status"] == "down"
    assert (await client.http.post("/api/v1/demo/assistant", json={"down": False}, headers=L1)).status_code == 403
    on = await client.http.post("/api/v1/demo/assistant", json={"down": False}, headers=REVIEWER)
    assert on.json()["status"] == "ok"


async def test_review_routes_stats_governance_and_the_policy_switch(client_for: Any) -> None:
    client = await client_for(handover_diagnosis())
    await client.start("INC-00316", REVIEWER, mode="one_pass")
    stats = (await client.http.get("/api/v1/stats", headers=REVIEWER)).json()
    assert stats["spend"]["cap_usd"] == 40.0 and stats["runs"]["total"] >= 1
    numbers = (await client.http.get("/api/v1/stats/tickets", headers=REVIEWER)).json()
    assert numbers["one_pass"]["handover"]["runs"] >= 1 and "clicks" in numbers["note"]
    assert (await client.http.get("/api/v1/stats", headers=L1)).status_code == 403
    runs = (await client.http.get("/api/v1/runs", headers=REVIEWER)).json()
    assert runs and "cost_usd" in runs[0]
    stores = (await client.http.get("/api/v1/stores")).json()
    assert any(s["store_id"] == "SW-0048" for s in stores)
    governance = (await client.http.get("/api/v1/governance", headers=REVIEWER)).json()
    assert "search_knowledge" not in governance["permissions"]["understand"]
    assert governance["policies"][0]["status"] == "active"
    path = "/api/v1/governance/policies/POL-AUTO-001/status"
    assert (await client.http.post(path, json={"status": "suspended"}, headers=L1)).status_code == 403
    try:
        assert (await client.http.post(path, json={"status": "suspended"}, headers=REVIEWER)).status_code == 200
        governance = (await client.http.get("/api/v1/governance", headers=REVIEWER)).json()
        assert governance["policies"][0]["status"] == "suspended"
        assert governance["policy_changes"][0]["detail"]["after"] == "suspended"
    finally:
        await client.http.post(path, json={"status": "active"}, headers=REVIEWER)


async def test_a_ticket_from_a_pasted_json_or_a_title_and_description(client_for: Any) -> None:
    client = await client_for(handover_diagnosis())
    pasted = {
        "ticket_id": "INC-00316",
        "store_id": "SW-0048",
        "subject": "Receipt printer offline",
        "description": "It stopped printing.",
        "priority": "P2",
        "category": "Printers",
    }
    created = await client.http.post("/api/v1/tickets", json={"ticket_json": pasted}, headers=REVIEWER)
    assert created.status_code == 201
    new_id = created.json()["ticket_id"]
    assert new_id != "INC-00316" and new_id.startswith("INC-9")  # the sample itself is never changed
    from agent_suite.db.models import TicketRow

    async with get_sessionmaker()() as session:
        row = await session.get(TicketRow, new_id)
    assert row is not None and row.source == "import" and row.priority == "P2" and row.store_name
    bare = await client.http.post(
        "/api/v1/tickets", json={"subject": "Printer", "description": "Not printing"}, headers=REVIEWER
    )
    assert bare.status_code == 201
    empty = await client.http.post("/api/v1/tickets", json={}, headers=REVIEWER)
    assert empty.status_code == 422


async def test_the_sample_list_carries_the_form_fields_of_the_stores_own_tickets(client_for: Any) -> None:
    client = await client_for(handover_diagnosis())
    response = await client.http.get("/api/v1/samples", headers=STORE_48)
    assert response.status_code == 200, response.text
    samples = [item for items in response.json().values() for item in items]
    assert samples and all(item["store_id"] == "SW-0048" for item in samples)
    demo = next(item for item in samples if item["ticket_id"] == "INC-00316")
    assert demo["kind"] == "demo"
    assert demo["asset_id"] == "PRN-0048-P1"
    assert "restart" in demo["description"].lower()
    # Our plain-language sample for this store: its own group, and no device, priority or category, like a
    # ticket a store manager types.
    [plain] = response.json()["plain"]
    assert plain["ticket_id"] == "INC-70001" and plain["asset_id"] == "" and plain["category"] == ""
