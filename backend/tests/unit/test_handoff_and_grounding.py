"""The handoff completeness check and Check's code checks on the drafts."""

from __future__ import annotations

from agent_suite.domain.models import HandoffText, LookupContext, TicketRecord
from agent_suite.engine.guardrails.grounding import check_handoff, check_texts
from agent_suite.engine.handoff import build_handoff
from tests.forms import fact, understand_form
from tests.unit.test_decide_rules import PRINTER


def test_handoff_with_all_four_fields_is_complete() -> None:
    record = TicketRecord(form=understand_form(), complete=True)
    handoff = build_handoff(record, LookupContext(device=PRINTER), HandoffText(summary="s", recommendation="r"))
    assert handoff.complete and handoff.asset_id == "PRN-0048-P1"
    assert handoff.error_text == "No error code or message is shown."
    assert handoff.summary == "s" and check_handoff(handoff) == []


def test_handoff_lists_what_is_missing() -> None:
    form = understand_form(steps_tried=fact("unknown", "none"), steps_already_tried=[], impact=fact("unknown", "none"))
    handoff = build_handoff(TicketRecord(form=form), LookupContext(device=None))
    assert not handoff.complete
    assert handoff.missing_fields == ["the asset id", "the steps tried with their outcomes", "the store impact"]
    assert check_handoff(handoff)[0].severity == "warning"


def test_handoff_counts_not_sure_as_answered() -> None:
    form = understand_form(error=fact("not_sure", "store_answer"), error_texts=[])
    handoff = build_handoff(TicketRecord(form=form), LookupContext(device=PRINTER))
    assert handoff.complete and handoff.error_text.startswith("Not sure")


def test_grounding_passes_texts_built_from_the_sources() -> None:
    issues = check_texts(
        {"store message": 'Please "press and hold the FEED button" on PRN-0048-P1.'},
        sources=["Press and hold the **FEED button** on the printer"],
        known_assets={"PRN-0048-P1"},
    )
    assert issues == []


def test_grounding_blocks_a_misquote_an_invented_code_and_an_unknown_asset() -> None:
    issues = check_texts(
        {"L1 note": 'The runbook says "hold the FEED button for ten seconds". Error 0x80070005 on PRN-0099-P1.'},
        sources=["Press and hold the FEED button for 3–5 seconds"],
        known_assets={"PRN-0048-P1"},
    )
    problems = " ".join(i.problem for i in issues)
    assert all(i.severity == "blocker" for i in issues) and len(issues) == 3
    assert "quote" in problems and "0x80070005" in problems and "PRN-0099-P1" in problems


def test_grounding_does_not_take_a_store_id_for_an_asset_id() -> None:
    issues = check_texts(
        {"L1 note": "Store SW-0048 reported it; earlier ticket INC-00170 was the same device PRN-0048-P1."},
        sources=["any"],
        known_assets={"PRN-0048-P1"},
    )
    assert issues == []


def test_texts_may_quote_the_code_built_handoff_and_the_questions() -> None:
    from agent_suite.domain.models import QuestionRoundRecord, RoundChoice, RoundQuestion
    from agent_suite.engine.nodes.check import sources
    from agent_suite.engine.state import WorkflowState

    form = understand_form(error_texts=["Printer Offline", "ERR-P502"], error=fact("known", "ticket"))
    question = RoundQuestion(
        fact="problem",
        text="Is the drawer flag set?",
        choices=[RoundChoice(id="a", label="Yes — config flag DRAWER_VOID=0", asset_id="")],
    )
    state = WorkflowState(
        run_id="RUN-1",
        ticket_id="INC-1",
        record=TicketRecord(
            form=form, rounds=[QuestionRoundRecord(round_no=1, questions=[question], mode="would_ask")]
        ),
        lookups=LookupContext(device=PRINTER),
    )
    issues = check_texts(
        {"handoff": 'The error was "Printer Offline; ERR-P502" and "Yes — config flag DRAWER_VOID=0".'},
        sources=sources(state, {}),
        known_assets={"PRN-0048-P1"},
    )
    assert issues == []


def test_a_quote_with_a_trailing_full_stop_still_matches() -> None:
    issues = check_texts(
        {"handoff": 'The runbook lists "Printer was working previously; no recent changes to network."'},
        sources=["- Printer was working previously; no recent changes to network, POS software"],
        known_assets=set(),
    )
    assert issues == []


def test_a_quote_may_join_the_subject_and_the_description() -> None:
    # From a manual test: the L1 note quoted the subject and the description of a form ticket as one sentence pair.
    sources = ["Printer not working", "Please help"]
    joined = check_texts(
        {"L1 note": 'The ticket says "Printer not working. Please help".'}, sources=sources, known_assets=set()
    )
    assert joined == []
    invented = check_texts(
        {"L1 note": 'The ticket says "Printer not working. Please call me back".'}, sources=sources, known_assets=set()
    )
    assert invented and "is not in the sources" in invented[0].problem


def test_the_text_between_two_short_quotes_is_not_a_quote() -> None:
    # From a live run: "printed" is too short to look up, and its closing mark was taken for an opening one.
    note = (
        'Screen s1: The store answered "printed". Approved fix: The automation restarted the print service. '
        'Screen verify-test-print: The store answered "printed". Screen s3 (check the status shows "Online") is open.'
    )
    assert check_texts({"L1 note": note}, sources=["printed", "Online"], known_assets=set()) == []


def test_a_made_up_quote_after_short_quotes_is_still_found() -> None:
    note = 'The store answered "printed" and "yes". The runbook says "hold the FEED button for ten seconds".'
    [issue] = check_texts(
        {"L1 note": note}, sources=["Press and hold the FEED button for 3 to 5 seconds"], known_assets=set()
    )
    assert "hold the FEED button for ten seconds" in issue.problem
    [curly] = check_texts(
        {"L1 note": "They said “ok” and “the roof fell on the printer today”."}, sources=["ok"], known_assets=set()
    )
    assert "the roof fell" in curly.problem


def test_a_stray_mark_does_not_shift_the_quotes_of_the_next_paragraph() -> None:
    stray = 'The paper is 3" wide.'
    clean = 'The store answered "printed" and after that the till was left alone, so "yes" it is.'
    assert check_texts({"L1 note": f"{stray}\n\n{clean}"}, sources=["printed"], known_assets=set()) == []
    made_up = 'The runbook says "hold the FEED button for ten seconds".'
    assert len(check_texts({"L1 note": f"{stray}\n\n{made_up}"}, sources=["FEED"], known_assets=set())) == 1
