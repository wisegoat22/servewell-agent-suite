"""The platform stand-in's REST routes and store-level access."""

from __future__ import annotations

from typing import Any

from agent_suite.config import get_settings
from agent_suite.db.loader import table_counts
from agent_suite.db.session import get_sync_engine

STORE_48 = {"X-Role": "store_manager", "X-Store-Id": "SW-0048"}


def test_row_counts_match_the_data_pack() -> None:
    assert get_settings().pack_dir.exists()
    assert table_counts(get_sync_engine()) == {
        "stores": 120,
        "assets": 477,
        "sla_matrix": 28,
        "known_issues": 21,
        "sample_tickets": 262,  # the data pack's 256 and our 6 in plain words
    }


async def test_store_manager_sees_own_store(api: Any) -> None:
    response = await api.get("/platform/stores/SW-0048/assets", headers=STORE_48)
    assert response.status_code == 200
    ids = {a["asset_id"] for a in response.json()}
    assert {"PRN-0048-P1", "POS-0048-T1"} <= ids


async def test_store_manager_cannot_see_another_store(api: Any) -> None:
    assert (await api.get("/platform/stores/SW-0111/assets", headers=STORE_48)).status_code == 403
    assert (await api.get("/platform/assets/PRN-0111-P1", headers=STORE_48)).status_code == 403
    assert (await api.get("/platform/tickets/INC-00162", headers=STORE_48)).status_code == 403


async def test_store_manager_header_must_name_a_store(api: Any) -> None:
    assert (await api.get("/platform/stores/SW-0048", headers={"X-Role": "store_manager"})).status_code == 403


async def test_sla_and_known_issues(api: Any) -> None:
    sla = (await api.get("/platform/sla", params={"priority": "P2", "category": "Printers"})).json()
    assert sla["first_response_minutes"] == 30
    issues = (await api.get("/platform/known-issues", params={"system": "FoodTech POS", "version": "v4.2.1"})).json()
    assert issues and issues[0]["version"] == "v4.2.1"


async def test_demo_device_status_is_simulated(api: Any) -> None:
    status = (await api.get("/platform/assets/PRN-0048-P1/status", headers=STORE_48)).json()
    assert status["available"] is True
    assert status["print_service_state"] == "stopped"
    assert status["queued_jobs"] == 3
    assert status["simulated"] is True
    other = (await api.get("/platform/assets/POS-0048-T1/status", headers=STORE_48)).json()
    assert other["available"] is False


async def test_policy_record(api: Any) -> None:
    policy = (
        await api.get("/platform/automation-policies/restart_print_service", params={"asset_type": "Receipt Printer"})
    ).json()
    assert policy["status"] == "active" and policy["sample"] is True


async def test_ticket_route_for_reviewer_masks_phone(api: Any) -> None:
    ticket = (await api.get("/platform/tickets/INC-00316")).json()
    assert "99303" not in ticket["contact_phone"]


async def test_only_reviewer_may_update_a_ticket(api: Any) -> None:
    response = await api.patch("/platform/tickets/INC-00316", json={"fields": {"priority": "P2"}}, headers=STORE_48)
    assert response.status_code == 403
