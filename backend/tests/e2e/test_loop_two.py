"""Loop 2 end to end with scripted model responses: Diagnose, Decide, the plan validator, Write and Check,
and the one-pass path that ends after Act."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.models import CheckResult, Issue, RunMode, StoreMessage
from agent_suite.engine.state import WorkflowState
from tests.e2e.harness import make_runner, run_row, start
from tests.e2e.test_session_flows import screen_for, store_comments
from tests.fakes import ScriptedTransport, json_answer, tool_call, tool_turn
from tests.forms import understand_form
from tests.helpers import insert_ticket
from tests.plans import (
    L1_TEXT,
    PASSED,
    REJECTED,
    RUNBOOK,
    STORE_TEXT,
    StubbedSearch,
    diagnosis,
    good_plan,
    script_diagnosis,
    script_loop_two,
)


@pytest.fixture
async def stub(indexed: None, kb_dirs: list[Path]) -> StubbedSearch:
    return StubbedSearch(get_sessionmaker(), kb_dirs)


def call_order(transport: ScriptedTransport) -> list[str]:
    return [f"{step}:{n}" for step, n, _ in transport.calls]


def check_result(state: WorkflowState) -> str:
    return next(line.result for line in state.checks.lines if line.name == "Check")


async def test_one_pass_run_ends_after_act_with_the_case_record(checkpointer: Any, stub: StubbedSearch) -> None:
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    transport.add("diagnose", 1, tool_turn(tool_call("get_document", {"doc_id": RUNBOOK})))
    script_loop_two(transport, diagnosis(), diagnose_from=2)
    runner = make_runner(checkpointer, stub, transport)
    run_id = await start(runner, "INC-00316", RunMode.ONE_PASS)

    state = await runner.state(run_id)
    assert state is not None and state.route == "end"
    assert state.decision is not None and state.decision.final_move == "guide"
    assert state.decision.routing_label == "l1_guided"
    assert state.plan_check is not None and state.plan_check.valid and state.plan_check.refs_grounded == 6
    assert state.drafts.check_state == "passed" and state.drafts.store_message is not None
    assert state.outcome is not None and state.outcome.note == "routing l1_guided"
    assert [line.name for line in state.checks.lines][-3:] == ["Plan grounding", "Check", "Limits and fallbacks"]
    row = await run_row(run_id)
    assert row.status == "completed" and row.first_reply_working_ms is not None
    second_call = transport.calls[2][2]["messages"][-1]["content"][0]["content"]
    assert second_call.startswith(f"doc_id: {RUNBOOK}")  # a document is passed as text, not JSON
    final = transport.calls[3][2]  # the tool turns carry no schema; the final call has it, with tools off
    assert final["tool_choice"] == {"type": "none"} and "format" in final["output_config"]
    assert "format" not in transport.calls[1][2]["output_config"]
    assert "cache_control" not in final and "cache_control" in transport.calls[2][2]
    assert transport.count("write_handoff") == 0


async def test_a_plan_that_fails_the_validator_goes_back_before_any_writer(
    checkpointer: Any, stub: StubbedSearch
) -> None:
    bad = good_plan()
    bad["screens"][0]["lines"][0]["source"]["quote"] = "Hold the FEED button for ten seconds"
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    script_diagnosis(transport, diagnosis(plan=bad), 1)
    script_loop_two(transport, diagnosis(), diagnose_from=3)
    runner = make_runner(checkpointer, stub, transport)
    run_id = await start(runner, "INC-00316", RunMode.ONE_PASS)

    order = call_order(transport)
    assert order.index("diagnose:4") < order.index("write_store:1")
    sent_back = transport.calls[order.index("diagnose:3")][2]["messages"][0]["content"]
    assert any("sent_back" in block["text"] and "ten seconds" in block["text"] for block in sent_back)
    state = await runner.state(run_id)
    assert state is not None and state.plan_check is not None
    assert state.plan_check.valid and not state.plan_check.first_attempt_valid
    assert state.drafts.check_state == "passed"
    assert check_result(state) == "passed at once"  # the validator sent the plan back, not Check


async def test_loop_two_failing_twice_sends_the_ticket_to_l1_marked_rejected(
    checkpointer: Any, stub: StubbedSearch
) -> None:
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    script_diagnosis(transport, diagnosis(), 1)
    script_loop_two(transport, diagnosis(), writes=2, checks=[REJECTED, REJECTED], diagnose_from=3)
    runner = make_runner(checkpointer, stub, transport)
    run_id = await start(runner, "INC-00316", RunMode.ONE_PASS)

    state = await runner.state(run_id)
    assert state is not None and state.outcome is not None and state.outcome.kind == "loop_two_failed"
    assert state.drafts.check_state == "rejected"
    assert state.decision is not None and state.decision.final_move == "hand_to_l1"
    assert state.decision.l1_recommendation == "needs_l1_person"
    assert transport.count("diagnose") == 4 and transport.count("check") == 2
    assert any(line.name == "Check" and not line.ok for line in state.checks.lines)
    assert (await run_row(run_id)).first_reply_working_ms is None  # no text passed, so no first reply


async def test_a_code_blocker_skips_the_judge_and_goes_back_once(checkpointer: Any, stub: StubbedSearch) -> None:
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    script_diagnosis(transport, diagnosis(), 1)
    transport.add("write_store", 1, json_answer(StoreMessage(text="Your printer PRN-0999-P9 shows error 0x8007.")))
    transport.add("write_l1", 1, json_answer(L1_TEXT))
    script_diagnosis(transport, diagnosis(), 3)
    transport.add("write_store", 2, json_answer(StoreMessage(text="An L1 support person will help.")))
    transport.add("write_l1", 2, json_answer(L1_TEXT))
    transport.add("check", 2, json_answer(PASSED))
    runner = make_runner(checkpointer, stub, transport)
    run_id = await start(runner, "INC-00316", RunMode.ONE_PASS)

    state = await runner.state(run_id)
    assert state is not None and state.drafts.check_state == "passed" and state.check_attempts == 2
    assert check_result(state) == "passed after one retry"
    assert transport.count("check") == 1  # the first attempt was stopped by code, with no judge call
    second_writer = transport.calls[call_order(transport).index("write_store:2")][2]["messages"][0]["content"]
    assert any("sent_back_by_check" in block["text"] for block in second_writer)


async def test_move_ask_in_one_pass_becomes_a_handover_with_the_fact_listed(
    checkpointer: Any, stub: StubbedSearch
) -> None:
    ask = diagnosis(
        first_move="ask",
        has_plan=False,
        missing_facts=["which printer"],
        ask=[{"fact": "device", "text": "Which printer?", "choices": []}],
    )
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    script_loop_two(transport, ask)
    runner = make_runner(checkpointer, stub, transport)
    run_id = await start(runner, "INC-00316", RunMode.ONE_PASS)

    state = await runner.state(run_id)
    assert state is not None and state.decision is not None
    assert state.decision.proposed_move == "ask" and state.decision.final_move == "hand_to_l1"
    assert any("which printer" in reason for reason in state.decision.reasons)
    assert state.decision.routing_label == "l1_guided"


async def test_a_rejected_not_it_text_is_rewritten_once_then_goes_to_l1(checkpointer: Any, stub: StubbedSearch) -> None:
    transport = ScriptedTransport(
        {("understand", 1): [json_answer(understand_form(is_it_issue=False, device_family="unknown"))]}
    )
    script_loop_two(transport, writes=2, checks=[REJECTED, REJECTED])
    runner = make_runner(checkpointer, stub, transport)
    run_id = await start(runner, "INC-00316", RunMode.ONE_PASS)

    state = await runner.state(run_id)
    assert state is not None and state.outcome is not None and state.outcome.kind == "loop_two_failed"
    assert transport.count("diagnose") == 0 and transport.count("write_store") == 2
    assert state.decision is not None and state.decision.rules_applied[0] == "2"
    assert state.drafts.check_state == "rejected"


STAFF_ONLY = CheckResult(
    passed=False,
    issues=[
        Issue(severity="blocker", where="handoff, summary", problem="The summary invents an escalation rule."),
        Issue(severity="warning", where="plan, screen s2", problem="The section rests on an unconfirmed fact."),
    ],
    steps_checked=3,
    steps_grounded=3,
)


async def test_a_blocker_only_in_a_staff_text_still_gives_the_store_its_steps(
    checkpointer: Any, stub: StubbedSearch
) -> None:
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    script_loop_two(transport, diagnosis(), checks=[STAFF_ONLY])
    runner = make_runner(checkpointer, stub, transport)
    ticket_id = await insert_ticket()
    run_id = await start(runner, ticket_id)

    state = await runner.state(run_id)
    assert state is not None and state.drafts.check_state == "store_passed"
    assert state.check_attempts == 1 and transport.count("check") == 1 and transport.count("write_store") == 1
    assert (await screen_for(run_id)).kind == "steps"  # the store got its checked steps
    assert STORE_TEXT.text in await store_comments(ticket_id)
    line = next(line for line in state.checks.lines if line.name == "Check")
    assert not line.ok and "store's reply and steps" in line.result
    assert (await run_row(run_id)).first_reply_working_ms is not None


async def test_a_code_blocker_only_in_the_l1_note_still_has_the_store_texts_judged(
    checkpointer: Any, stub: StubbedSearch
) -> None:
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    script_diagnosis(transport, diagnosis(), 1)
    transport.add("write_store", 1, json_answer(STORE_TEXT))
    invented = L1_TEXT.model_copy(
        update={"what_the_assistant_found": 'The store wrote "the dragon ate our receipt roll".'}
    )
    transport.add("write_l1", 1, json_answer(invented))
    transport.add("check", 1, json_answer(PASSED))
    runner = make_runner(checkpointer, stub, transport)
    run_id = await start(runner, "INC-00316", RunMode.ONE_PASS)

    state = await runner.state(run_id)
    assert state is not None and state.drafts.check_state == "store_passed"
    assert transport.count("check") == 1  # the judge still read the store's texts and the plan
    assert any(i.where == "L1 note" and i.severity == "blocker" for i in state.drafts.check_issues)
