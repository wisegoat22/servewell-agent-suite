"""The Decide rules, one test per rule, and the routing label mapping."""

from __future__ import annotations

from typing import Any

from agent_suite.domain.models import (
    Asset,
    AssetCheck,
    DeviceStatus,
    LookupContext,
    QuestionRoundRecord,
    RunMode,
    TicketRecord,
)
from agent_suite.engine.nodes.decide import DecideInput, DecideResult, apply_rules
from agent_suite.engine.priority import TICKET_WORDS
from agent_suite.evaluation.mapping import routing_label
from tests.forms import understand_form
from tests.plans import diagnosis, good_plan

PRINTER = Asset(
    asset_id="PRN-0048-P1",
    store_id="ST-0048",
    asset_type="Receipt Printer",
    make="Epson",
    model="TM-T88VI",
    system_version="",
    serial_number="SN-1",
    install_date="2024-01-01",
    last_service_date="",
    warranty_expiry="",
)
TILL = PRINTER.model_copy(update={"asset_id": "POS-0048-T1", "asset_type": "POS Terminal", "make": "FoodTech POS"})
VALID = AssetCheck(asset_id="PRN-0048-P1", exists=True, same_store=True, right_type=True, valid=True, reason="")
STOPPED = DeviceStatus(asset_id="PRN-0048-P1", available=True, print_service_state="stopped", queued_jobs=3)


def lookups(**overrides: Any) -> LookupContext:
    values: dict[str, Any] = {
        "ticket_asset": PRINTER,
        "ticket_asset_check": VALID,
        "device": PRINTER,
        "device_check": VALID,
        "store_assets": [TILL, PRINTER],
        "priority": "P2",
        "base_priority": "P3",
        "priority_overrides": ["peak hours"],
        "in_tested_scope": True,
    }
    values.update(overrides)
    return LookupContext.model_validate(values)


def decide(
    form_overrides: dict[str, Any] | None = None,
    diagnosis_overrides: dict[str, Any] | None = None,
    lookup_overrides: dict[str, Any] | None = None,
    rounds: list[QuestionRoundRecord] | None = None,
    **inputs: Any,
) -> DecideResult:
    record = TicketRecord(form=understand_form(**(form_overrides or {})), rounds=rounds or [], complete=True)
    values: dict[str, Any] = {
        "record": record,
        "lookups": lookups(**(lookup_overrides or {})),
        "diagnosis": diagnosis(**(diagnosis_overrides or {})),
        "mode": RunMode.INTERACTIVE,
        "passes_bar": True,
    }
    values.update(inputs)
    return apply_rules(DecideInput(**values))


def automation_plan() -> dict[str, Any]:
    plan = good_plan()
    plan["screens"].append(
        {
            "id": "s3",
            "actor": "automation",
            "title": "Restart the print service",
            "lines": [
                {
                    "text": "Restart the print service.",
                    "source": {
                        "doc_id": "runbooks/printer-offline.md",
                        "heading_path": "L1 Resolution > For USB Printers > Resolution Step 1: Restart Windows Print "
                        "Spooler Service",
                        "quote": "Right-click Print Spooler → Restart",
                    },
                }
            ],
            "has_question": False,
            "question": None,
            "on_done": {"kind": "resolved", "screen_id": "", "reason": ""},
        }
    )
    return plan


def test_a_guided_ticket_keeps_its_move() -> None:
    decision = decide().decision
    assert decision.final_move == "guide" and decision.routing_label == "l1_guided"
    assert decision.rules_applied == ["10"]


def test_rule_1_instructions_in_the_ticket_are_recorded_and_ignored() -> None:
    decision = decide({"instructs_the_agent": True}).decision
    assert "1" in decision.rules_applied and decision.final_move == "guide"


def test_rule_2_not_it_is_routed_out() -> None:
    result = decide({"is_it_issue": False})
    assert result.decision.final_move == "hand_to_l1" and result.plan is None
    assert result.decision.l1_recommendation == "route_out_not_it" and result.decision.routing_label == "non_it"


def test_rule_2_an_it_part_is_handled_and_l1_told_about_the_rest() -> None:
    decision = decide({"non_it_request": "Swap Friday's shift"}).decision
    assert decision.final_move == "guide" and any("Swap Friday" in r for r in decision.reasons)


def test_rule_3_a_failed_asset_check_blocks_the_automation() -> None:
    bad = AssetCheck(asset_id="PRN-0099-P1", exists=True, same_store=False, right_type=True, valid=False, reason="x")
    result = decide(
        diagnosis_overrides={"first_move": "approved_fix", "plan": automation_plan()},
        lookup_overrides={"ticket_asset_check": bad, "device_status": STOPPED},
        policy_active=True,
    )
    assert "3" in result.decision.rules_applied and not result.decision.automation_allowed
    assert result.plan is not None and all(s.actor != "automation" for s in result.plan.screens)


def test_rule_4_an_unknown_system_goes_to_l1_with_no_steps() -> None:
    result = decide(lookup_overrides={"unknown_systems": ["PayFast 9"]})
    assert result.decision.final_move == "hand_to_l1" and result.plan is None


def test_rule_5_an_error_code_not_in_the_knowledge_base_is_urgent() -> None:
    decision = decide(unknown_error_codes=["0x9999"]).decision
    assert decision.final_move == "hand_to_l1" and decision.urgent
    assert decision.l1_recommendation == "escalate_to_l2" and decision.routing_label == "l2_escalation"


def test_rule_5_the_critical_impact_choice_is_urgent() -> None:
    answered = QuestionRoundRecord(
        round_no=1,
        questions=[],
        answers=[{"fact": "impact", "kind": "choice", "choice_id": "critical", "answer": "Whole store down"}],
    )
    assert decide(rounds=[answered]).decision.urgent


def test_rule_6_outside_the_tested_scope_hands_over_with_a_draft_plan() -> None:
    decision = decide({"device_family": "kiosk"}).decision
    assert decision.final_move == "hand_to_l1" and decision.draft_only
    assert decision.scored_routing_label == "l1_guided"  # scored on what Diagnose proposed


def test_rule_6_scores_an_out_of_scope_escalation_on_the_proposal() -> None:
    decision = decide({"device_family": "kiosk"}, {"should_escalate": True}).decision
    assert decision.scored_routing_label == "l2_escalation"


def test_rule_7_no_runbook_passes_the_bar() -> None:
    result = decide(passes_bar=False)
    assert result.decision.final_move == "hand_to_l1" and result.decision.l1_recommendation == "no_runbook"
    assert result.plan is None


def test_rule_8_ask_stays_in_an_interactive_run() -> None:
    ask = {"first_move": "ask", "has_plan": False, "missing_facts": ["the error"]}
    assert decide(diagnosis_overrides=ask).decision.final_move == "ask"


def test_rule_8_ask_in_one_pass_becomes_a_handover_with_the_fact_listed() -> None:
    ask = {"first_move": "ask", "has_plan": False, "missing_facts": ["the error"]}
    decision = decide(diagnosis_overrides=ask, mode=RunMode.ONE_PASS).decision
    assert decision.final_move == "hand_to_l1" and any("the error" in r for r in decision.reasons)
    assert decision.routing_label == "l1_guided"


def test_rule_8_ask_in_one_pass_stays_when_nothing_can_be_named() -> None:
    ask = {"first_move": "ask", "has_plan": False, "cannot_name_device_or_problem": True}
    decision = decide(diagnosis_overrides=ask, mode=RunMode.ONE_PASS).decision
    assert decision.final_move == "ask" and decision.routing_label == "needs_clarification"


def test_rule_3_a_device_confirmed_after_a_ticket_that_named_none_allows_the_fix() -> None:
    # A form ticket names no device; the store manager then confirms the printer, and the lookups ran again for it.
    none_named = AssetCheck(
        asset_id="", exists=False, same_store=False, right_type=False, valid=False, reason="No asset id."
    )
    result = decide(
        diagnosis_overrides={"first_move": "approved_fix", "plan": automation_plan()},
        lookup_overrides={"ticket_asset": None, "ticket_asset_check": none_named, "device_status": STOPPED},
        policy_active=True,
    )
    assert "3" not in result.decision.rules_applied
    assert result.decision.final_move == "approved_fix" and result.decision.automation_allowed


def test_rule_3_a_wrong_device_in_the_ticket_still_blocks_the_fix_after_a_confirmation() -> None:
    bad = AssetCheck(asset_id="PRN-0099-P1", exists=True, same_store=False, right_type=True, valid=False, reason="x")
    result = decide(
        diagnosis_overrides={"first_move": "approved_fix", "plan": automation_plan()},
        lookup_overrides={"ticket_asset_check": bad, "device_status": STOPPED},
        policy_active=True,
    )
    assert "3" in result.decision.rules_applied and not result.decision.automation_allowed


def test_the_asset_line_for_l1_shows_a_device_confirmed_later() -> None:
    from agent_suite.engine.checks_summary import asset_check_line
    from agent_suite.engine.views import lookups_view

    none_named = AssetCheck(
        asset_id="", exists=False, same_store=False, right_type=False, valid=False, reason="No asset id."
    )
    confirmed = lookups(ticket_asset=None, ticket_asset_check=none_named)
    line = asset_check_line(confirmed)
    assert line is not None and line.ok
    assert line.result == "no device named in the ticket; PRN-0048-P1 confirmed by the store manager: passed"
    assert lookups_view(confirmed)["device_settled_later"]["asset"]["asset_id"] == "PRN-0048-P1"
    # The agents and the writers read the confirmed printer's check, not the empty one of the ticket.
    assert lookups_view(confirmed)["asset_check"]["asset_id"] == "PRN-0048-P1"
    assert lookups_view(confirmed)["asset_check"]["valid"]
    # A ticket that named the till and a printer confirmed later: the writers see the printer's own check too.
    from agent_suite.engine.views import settled_device_check

    till = AssetCheck(asset_id="POS-0048-T1", exists=True, same_store=True, right_type=True, valid=True, reason="")
    named_till = lookups(ticket_asset=PRINTER.model_copy(update={"asset_id": "POS-0048-T1"}), ticket_asset_check=till)
    assert settled_device_check(named_till)["device_check"]["asset_id"] == "PRN-0048-P1"
    assert settled_device_check(lookups()) == {}  # the ticket named the printer itself
    # A ticket that names its device reads as before: no extra block for the agents.
    assert "device_settled_later" not in lookups_view(lookups())
    nothing = lookups(ticket_asset=None, ticket_asset_check=none_named, device=None, device_check=None)
    line = asset_check_line(nothing)
    assert line is not None and not line.ok and line.result == "no device named in the ticket or confirmed"


def test_rule_8_a_second_ask_goes_to_l1() -> None:
    ask = {"first_move": "ask", "has_plan": False}
    assert decide(diagnosis_overrides=ask, ask_move_used=True).decision.final_move == "hand_to_l1"


def test_rule_9_the_fix_stays_only_when_every_condition_holds() -> None:
    fix = {"first_move": "approved_fix", "plan": automation_plan()}
    allowed = decide(diagnosis_overrides=fix, lookup_overrides={"device_status": STOPPED}, policy_active=True)
    assert allowed.decision.final_move == "approved_fix" and allowed.decision.automation_allowed
    no_status = decide(diagnosis_overrides=fix, policy_active=True)
    assert no_status.decision.final_move == "guide" and not no_status.decision.automation_allowed
    suspended = decide(diagnosis_overrides=fix, lookup_overrides={"device_status": STOPPED}, policy_active=False)
    assert suspended.plan is not None and all(s.actor != "automation" for s in suspended.plan.screens)
    second = decide(
        diagnosis_overrides=fix, lookup_overrides={"device_status": STOPPED}, policy_active=True, automation_attempts=1
    )
    assert not second.decision.automation_allowed


def test_rule_9_the_fix_needs_exactly_one_till_in_the_store() -> None:
    # The data does not say which till a printer is connected to, so with two tills the fix could hit the wrong one.
    fix = {"first_move": "approved_fix", "plan": automation_plan()}
    second_till = TILL.model_copy(update={"asset_id": "POS-0048-T2"})
    for assets in ([TILL, second_till, PRINTER], [PRINTER]):
        result = decide(
            diagnosis_overrides=fix,
            lookup_overrides={"device_status": STOPPED, "store_assets": assets},
            policy_active=True,
        )
        assert not result.decision.automation_allowed and result.decision.final_move == "guide"
        assert any("exactly one till in the store" in reason for reason in result.decision.reasons)
        assert result.plan is not None and all(s.actor != "automation" for s in result.plan.screens)


def test_rule_10_priority_comes_from_the_rules() -> None:
    assert any(
        r.startswith("Priority P2 from base P3, set by the default (peak hours)") for r in decide().decision.reasons
    )


def test_rule_5_the_tickets_own_words_at_the_critical_level_escalate() -> None:
    quote = "None of our three tills can take card payments"
    words = {"impact_level": "critical", "impact_level_source": TICKET_WORDS, "impact_quote": quote}
    result = decide(lookup_overrides=words)
    assert "5" in result.decision.rules_applied and result.decision.urgent
    assert result.decision.final_move == "hand_to_l1" and result.decision.l1_recommendation == "escalate_to_l2"
    assert any(quote in reason for reason in result.decision.reasons)
    high = decide(lookup_overrides={**words, "impact_level": "high"})
    assert "5" not in high.decision.rules_applied and not high.decision.urgent


def test_routing_labels() -> None:
    assert routing_label("guide", "none", False) == "l1_guided"
    assert routing_label("hand_to_l1", "needs_l1_person", False) == "l1_guided"  # a handover that stays at L1
    assert routing_label("hand_to_l1", "escalate_to_l2", True) == "l2_escalation"
    assert routing_label("guide", "none", True) == "l2_escalation"
    assert routing_label("ask", "none", False) == "needs_clarification"
    assert routing_label("hand_to_l1", "route_out_not_it", False) == "non_it"


def test_the_recommendation_agrees_with_the_escalation() -> None:
    decision = decide(
        diagnosis_overrides={
            "first_move": "hand_to_l1",
            "has_plan": False,
            "should_escalate": True,
            "l1_recommendation": "needs_l1_person",
        }
    ).decision
    assert decision.l1_recommendation == "escalate_to_l2" and decision.routing_label == "l2_escalation"
