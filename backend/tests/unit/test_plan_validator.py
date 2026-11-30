"""The plan validator: a good plan passes; a false quote, a store screen citing
an L1 section, a missing next screen and a loop each fail."""

from __future__ import annotations

from typing import Any

from agent_suite.config import get_settings
from agent_suite.domain.models import GuidedPlan, KbDocument
from agent_suite.engine.guardrails.plan_validator import PlanCheck, validate_plan
from tests.plans import RUNBOOK, good_plan, ref


def documents() -> dict[str, KbDocument]:
    path = get_settings().pack_dir / "kb" / RUNBOOK
    return {
        RUNBOOK: KbDocument(
            doc_id=RUNBOOK,
            title="Printer Offline or Not Detected",
            doc_type="runbook",
            device_family="receipt_printer",
            content=path.read_text(encoding="utf-8"),
            content_hash="test",
            headings=[],
        )
    }


def check(plan: dict[str, Any], automations: set[str] | None = None) -> PlanCheck:
    return validate_plan(
        GuidedPlan.model_validate(plan),
        documents(),
        primary_runbook=RUNBOOK,
        active_automations=automations or set(),
        max_store_screens=6,
    )


def test_good_plan_passes() -> None:
    result = check(good_plan())
    assert result.valid, result.problems
    assert result.refs_checked == result.refs_grounded == 6
    assert result.store_screens == 2


def test_bare_file_name_and_leading_title_are_accepted() -> None:
    plan = good_plan(runbook="printer-offline.md")
    plan["screens"][0]["lines"][0]["source"]["heading_path"] = (
        "Printer Offline or Not Detected > Immediate Steps (First 2 Minutes) > Printer Self-Test"
    )
    assert check(plan).valid


def test_a_false_quote_fails() -> None:
    plan = good_plan()
    plan["screens"][0]["lines"][0]["source"]["quote"] = "Press and hold the FEED button for 10 seconds"
    result = check(plan)
    assert not result.valid and "quote is not in" in result.problems[0]


def test_a_store_screen_citing_an_l1_section_fails() -> None:
    plan = good_plan()
    plan["screens"][1]["lines"].append(
        {
            "text": "Restart the spooler.",
            "source": ref(
                "Right-click Print Spooler → Restart",
                "L1 Resolution > For USB Printers > Resolution Step 1: Restart Windows Print Spooler Service",
            ),
        }
    )
    result = check(plan)
    assert not result.valid and any("may not cite" in p for p in result.problems)


def test_a_missing_next_screen_fails() -> None:
    plan = good_plan()
    plan["screens"][0]["question"]["options"][0]["next"]["screen_id"] = "s9"
    result = check(plan)
    assert not result.valid and any("does not exist" in p for p in result.problems)


def test_a_loop_fails() -> None:
    plan = good_plan()
    plan["screens"][1]["on_done"] = {"kind": "screen", "screen_id": "s1", "reason": ""}
    result = check(plan)
    assert not result.valid and any("loops" in p for p in result.problems)


def test_an_option_the_interface_adds_fails() -> None:
    plan = good_plan()
    plan["screens"][0]["question"]["options"][1]["label"] = "Something else"
    assert any("added by the interface" in p for p in check(plan).problems)


def test_more_than_six_store_screens_fails() -> None:
    plan = good_plan()
    extra = []
    for n in range(3, 9):
        screen = {**plan["screens"][1], "id": f"s{n}"}
        extra.append(screen)
    plan["screens"][1]["on_done"] = {"kind": "screen", "screen_id": "s3", "reason": ""}
    for n, screen in enumerate(extra, start=3):
        target = f"s{n + 1}" if n < 8 else ""
        screen["on_done"] = (
            {"kind": "screen", "screen_id": target, "reason": ""}
            if target
            else {"kind": "resolved", "screen_id": "", "reason": ""}
        )
    plan["screens"].extend(extra)
    result = check(plan)
    assert any("limit is 6" in p for p in result.problems)


def test_automation_screen_needs_an_active_policy_and_the_spooler_step() -> None:
    automation = {
        "id": "s3",
        "actor": "automation",
        "title": "Restart the print service",
        "lines": [
            {
                "text": "Restart the Windows print service on the POS terminal.",
                "source": ref(
                    "Right-click Print Spooler → Restart",
                    "L1 Resolution > For USB Printers > Resolution Step 1: Restart Windows Print Spooler Service",
                ),
            }
        ],
        "has_question": False,
        "question": None,
        "on_done": {"kind": "resolved", "screen_id": "", "reason": ""},
    }
    plan = good_plan()
    plan["screens"][1]["on_done"] = {"kind": "screen", "screen_id": "s3", "reason": ""}
    plan["screens"].append(automation)
    assert check(plan, {"restart_print_service"}).valid
    assert any("no automation" in p for p in check(plan).problems)
    automation["lines"][0]["source"] = ref("Verify the printer is powered on (check LED indicator)", "Immediate Steps")
    assert any("must cite the runbook step" in p for p in check(plan, {"restart_print_service"}).problems)
