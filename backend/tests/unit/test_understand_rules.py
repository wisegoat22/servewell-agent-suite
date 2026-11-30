"""The completeness check, the question rules and the priority rules (plan 18, unit tests 3, 15, 17 and 24)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone

from agent_suite.config import get_settings
from agent_suite.domain.models import (
    AskFact,
    Asset,
    AssetCheck,
    KnownIssue,
    LookupContext,
    QuestionRoundRecord,
    TicketRecord,
)
from agent_suite.engine.guardrails.question_check import QuestionCheck, build_questions, question_config
from agent_suite.engine.guardrails.record_check import check_record
from agent_suite.engine.guardrails.scope import check_asset
from agent_suite.engine.priority import IMPACT_PRIORITY, apply_priority_rules, in_peak_hours
from agent_suite.services.platform.markdown import parse, quote_in_section, section_text
from tests.forms import fact, understand_form

IST = timezone(timedelta(hours=5, minutes=30))
VALID = AssetCheck(asset_id="PRN-0048-P1", exists=True, same_store=True, right_type=True, valid=True, reason="ok")


def asset(asset_id: str, store: str = "SW-0111", kind: str = "Receipt Printer", make: str = "Epson") -> Asset:
    return Asset(
        asset_id=asset_id,
        store_id=store,
        asset_type=kind,
        make=make,
        model="TM",
        system_version="v1",
        serial_number="1",
        install_date="",
        last_service_date="",
        warranty_expiry="",
    )


def test_complete_record() -> None:
    assert check_record(understand_form(), VALID).complete


def test_each_of_the_four_facts_is_required() -> None:
    for name in ("device", "error", "steps_tried", "impact"):
        result = check_record(understand_form(**{name: fact("unknown", "none")}), VALID)
        assert not result.complete
        assert name in result.missing


def test_not_sure_and_none_count_as_answered() -> None:
    form = understand_form(error=fact("not_sure", "store_answer"), steps_tried=fact("none", "ticket"))
    assert check_record(form, VALID).complete
    no_device = understand_form(device=fact("not_sure", "store_answer"), device_asset_id="")
    assert check_record(no_device, None).complete


def test_a_device_that_is_not_an_asset_of_the_store_is_missing() -> None:
    foreign = check_asset("PRN-0111-P1", asset("PRN-0111-P1"), "SW-0048", "Printers")
    assert not foreign.valid and not foreign.same_store
    result = check_record(understand_form(device_asset_id="PRN-0111-P1"), foreign)
    assert "device" in result.missing
    assert not check_asset("PRN-9999-P9", None, "SW-0048", "Printers").exists


def ask(fact: str, device_type: str = "", suggestion: str = "") -> AskFact:
    return AskFact(fact=fact, device_type=device_type, suggestion=suggestion)  # type: ignore[arg-type]


def lookups_with(*assets: Asset, ticket_asset: Asset | None = None) -> LookupContext:
    check = AssetCheck(asset_id="", exists=True, same_store=True, right_type=True, valid=True, reason="ok")
    return LookupContext(
        store_assets=list(assets), ticket_asset=ticket_asset, ticket_asset_check=check if ticket_asset else None
    )


def build(asks: list[AskFact], lookups: LookupContext, answered: set[str] | None = None) -> QuestionCheck:
    return build_questions(
        asks,
        lookups=lookups,
        record=TicketRecord(),
        already_answered=answered or set(),
        max_questions=3,
        max_choices=5,
    )


STAR = asset("PRN-0111-P1", make="StarMC Print v2")
EPSON = asset("PRN-0111-P2", make="EpsonTM-T88VI")
POS = asset("POS-0111-T1", kind="POS Terminal", make="FoodTech POS")
WORDS = question_config()


def test_two_devices_of_a_kind_are_listed_from_the_store() -> None:
    result = build([ask("device", "Receipt Printer")], lookups_with(STAR, EPSON, POS))
    question = result.kept[0]
    assert question.text == WORDS["device"]["ask"]
    assert [c.asset_id for c in question.choices] == ["PRN-0111-P1", "PRN-0111-P2"]
    assert question.choices[1].label == "receipt printer, EpsonTM-T88VI (PRN-0111-P2)"


def test_a_device_the_ticket_points_to_is_offered_for_confirmation() -> None:
    result = build([ask("device", "Receipt Printer", "PRN-0111-P2")], lookups_with(STAR, EPSON, POS))
    question = result.kept[0]
    assert question.text == "Is this the device with the problem: the receipt printer, EpsonTM-T88VI (PRN-0111-P2)?"
    assert [(c.id, c.label.split(",")[0]) for c in question.choices] == [
        ("PRN-0111-P2", "Yes"),
        ("PRN-0111-P1", "No"),
    ]


def test_the_only_device_of_its_kind_is_confirmed_with_a_way_out() -> None:
    result = build([ask("device", "Receipt Printer")], lookups_with(EPSON, POS))
    assert [c.id for c in result.kept[0].choices] == ["PRN-0111-P2", "different_device"]
    assert result.kept[0].choices[1].label == "No, it is a different device"


def test_a_declined_device_is_not_offered_again() -> None:
    first = build([ask("device", "Receipt Printer")], lookups_with(EPSON, POS)).kept[0]
    answered = QuestionRoundRecord(
        round_no=1,
        questions=[first],
        answers=[{"fact": "device", "kind": "choice", "choice_id": "different_device", "answer": "No"}],
    )
    again = build_questions(
        [ask("device", "Receipt Printer")],
        lookups=lookups_with(EPSON, POS),
        record=TicketRecord(rounds=[answered]),
        already_answered=set(),
        max_questions=3,
        max_choices=5,
    ).kept[0]
    assert again.text == WORDS["device"]["ask"]
    assert [c.asset_id for c in again.choices] == ["POS-0111-T1"]


def test_a_settled_device_is_used_only_if_the_store_was_shown_it() -> None:
    # The store manager is shown only the Epson (the Star was not in the store's list at that point).
    shown = build([ask("device", "Receipt Printer", "PRN-0111-P2")], lookups_with(EPSON, POS)).kept[0]
    record = TicketRecord(
        rounds=[
            QuestionRoundRecord(
                round_no=1,
                questions=[shown],
                answers=[{"fact": "device", "kind": "other", "choice_id": "", "answer": "the only one we have"}],
            )
        ]
    )
    till = lookups_with(STAR, EPSON, POS, ticket_asset=POS)

    def lights(settled: str) -> list[str]:
        result = build_questions(
            [ask("error")],
            lookups=till,
            record=record,
            already_answered=set(),
            max_questions=1,
            max_choices=5,
            settled_device=settled,
        )
        return [c.id for c in result.kept[0].choices]

    assert "red_steady" in lights("PRN-0111-P2")  # shown to the store: the Epson's lights
    assert lights("PRN-0111-P1") == ["nothing_shown"]  # never shown: the till stays the device, no lights


def test_a_suggested_device_from_another_store_is_not_used() -> None:
    result = build([ask("device", "Receipt Printer", "PRN-0048-P1")], lookups_with(STAR, EPSON))
    assert result.kept[0].text == WORDS["device"]["ask"]
    assert "not an asset of this store" in result.notes[0]


def test_impact_uses_the_procedures_levels_and_confirms_a_suggestion() -> None:
    plain = build([ask("impact")], lookups_with()).kept[0]
    assert [c.id for c in plain.choices] == list(IMPACT_PRIORITY)
    confirm = build([ask("impact", suggestion="medium")], lookups_with()).kept[0]
    assert confirm.text.startswith("Your ticket suggests: one device is down or works badly")
    assert [c.id for c in confirm.choices] == ["medium", "critical", "high", "low"]
    assert confirm.choices[0].label == "Yes, that is right"
    assert confirm.choices[1].label == "No: The whole store cannot take orders or payments"


def test_error_choices_come_from_the_spec_sheet_of_the_devices_make() -> None:
    epson = build([ask("error")], lookups_with(EPSON, ticket_asset=EPSON)).kept[0]
    assert [c.id for c in epson.choices] == [c["id"] for c in WORDS["error"]["lights"]["EpsonTM-T88VI"]["choices"]]
    assert epson.other_label == "A message on the screen, or something else"
    star = build([ask("error")], lookups_with(STAR, ticket_asset=STAR)).kept[0]
    assert "no_lights" in [c.id for c in star.choices]


def test_error_is_open_when_the_make_has_no_light_table() -> None:
    question = build([ask("error")], lookups_with(POS, ticket_asset=POS)).kept[0]
    assert [c.id for c in question.choices] == ["nothing_shown"]
    assert question.other_label == "A light or a message"


def test_error_uses_the_device_confirmed_in_the_same_round() -> None:
    kept = build([ask("error"), ask("device", "Receipt Printer", "PRN-0111-P1")], lookups_with(STAR, EPSON)).kept
    assert [q.fact for q in kept] == ["error", "device"]
    assert "no_lights" in [c.id for c in kept[0].choices]


def test_steps_tried_and_the_problem_are_open_questions() -> None:
    steps, problem = build([ask("steps_tried"), ask("problem")], lookups_with()).kept
    assert [c.label for c in steps.choices] == ["Nothing yet"] and steps.other_label == "We tried something"
    assert problem.choices == [] and problem.other_label == "Describe it"


def test_answered_facts_are_dropped_and_a_round_keeps_three() -> None:
    result = build(
        [ask("error"), ask("steps_tried"), ask("impact"), ask("problem"), ask("device", "Receipt Printer")],
        lookups_with(STAR, EPSON),
        answered={"error"},
    )
    assert [q.fact for q in result.kept] == ["steps_tried", "impact", "problem"]
    assert any("already answered" in note for note in result.notes)


def test_every_light_choice_quotes_its_spec_sheet() -> None:
    for make, table in WORDS["error"]["lights"].items():
        path = next(root / table["doc_id"] for root in get_settings().kb_dirs if (root / table["doc_id"]).exists())
        doc = parse(path.read_text(encoding="utf-8"))
        for choice in table["choices"]:
            assert quote_in_section(doc, table["heading"], choice["quote"]), (make, choice["id"])


def test_the_impact_levels_are_the_escalation_procedures() -> None:
    """The same four levels, each with its own line and priority: none added, dropped, renamed or reworded."""
    words = WORDS["impact"]
    path = next(root / words["doc_id"] for root in get_settings().kb_dirs if (root / words["doc_id"]).exists())
    step = section_text(parse(path.read_text(encoding="utf-8")), words["heading"])
    assert step is not None, "the procedure has no such step"
    in_the_procedure = {
        name.lower(): (priority, text.strip())
        for name, priority, text in re.findall(r"\*\*(\w+) \((P\d)\)\*\*: (.+)", step)
    }
    ours = {level["id"]: (IMPACT_PRIORITY[level["id"]], level["quote"]) for level in words["levels"]}
    assert ours == in_the_procedure


def test_no_question_text_comes_from_the_agent() -> None:
    assert set(AskFact.model_fields) == {"fact", "device_type", "suggestion"}


def test_peak_hour_windows() -> None:
    assert in_peak_hours(datetime(2026, 1, 7, 18, 36, tzinfo=IST))
    assert in_peak_hours(datetime(2026, 1, 7, 11, 0, tzinfo=IST))
    assert not in_peak_hours(datetime(2026, 1, 7, 14, 0, tzinfo=IST))
    assert not in_peak_hours(datetime(2026, 1, 7, 21, 0, tzinfo=IST))
    assert not in_peak_hours(datetime(2026, 1, 7, 9, 30, tzinfo=IST))


def test_peak_hours_are_read_in_store_time_from_a_utc_time() -> None:
    # The database returns times in UTC: INC-00316 was opened at 18:36 in the store and comes back as 13:06 UTC.
    assert in_peak_hours(datetime(2026, 1, 7, 13, 6, tzinfo=UTC))  # 18:36 in the store
    assert in_peak_hours(datetime(2026, 1, 7, 7, 0, tzinfo=UTC))  # 12:30 lunch in the store
    assert not in_peak_hours(datetime(2026, 1, 7, 12, 0, tzinfo=UTC))  # 17:30 in the store, not peak
    assert not in_peak_hours(datetime(2026, 1, 7, 10, 0, tzinfo=UTC))  # 15:30 in the store


def test_priority_overrides() -> None:
    opened = datetime(2026, 1, 7, 18, 36, tzinfo=IST)
    result = apply_priority_rules(
        "P3", opened=opened, store_type="franchise", same_issue_earlier_30_days=0, known_issues=[]
    )
    assert result.final == "P2" and result.overrides == ["peak hours: one level up"]
    capped = apply_priority_rules(
        "P1", opened=opened, store_type="corporate", same_issue_earlier_30_days=3, known_issues=[]
    )
    assert capped.final == "P1"
    fix = KnownIssue(
        system="FoodTech POS", version="v4.2.1", release_date="", known_bugs="Flicker", patch_available="Yes", notes=""
    )
    lowered = apply_priority_rules(
        "P4", opened=None, store_type="franchise", same_issue_earlier_30_days=0, known_issues=[fix]
    )
    assert lowered.final == "P4"
    assert (
        apply_priority_rules("", opened=None, store_type="", same_issue_earlier_30_days=0, known_issues=[]).final
        == "P3"
    )


def test_impact_level_sets_the_base_priority() -> None:
    assert IMPACT_PRIORITY == {"critical": "P1", "high": "P2", "medium": "P3", "low": "P4"}
