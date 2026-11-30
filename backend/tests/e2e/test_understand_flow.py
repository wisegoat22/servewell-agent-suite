"""Understand and the pause, end to end with scripted model responses (plan 18: flow tests 19 to 25, 29).

A resume repeats no model call and no lookup; a stale answer is refused; a restart keeps a waiting run.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select

from agent_suite.core.clock import FakeClock
from agent_suite.db.models import QuestionRoundRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.exceptions import StaleAnswerError
from agent_suite.domain.models import RunMode
from agent_suite.engine.screens import Answer, AnswerEntry
from agent_suite.services.platform.local import LocalPlatform
from tests.e2e.harness import counts, make_runner, open_screen, run_row, start
from tests.fakes import ScriptedTransport, json_answer, tool_call, tool_turn
from tests.forms import fact, understand_form
from tests.helpers import insert_ticket
from tests.plans import handover_diagnosis, script_loop_two

WHICH_PRINTER = {
    "questions": [{"fact": "device", "device_type": "Receipt Printer", "suggestion": ""}],
    "settled_device": "",
}
FORM_162 = understand_form(device_asset_id="PRN-0111-P2", device=fact("known", "store_answer"), mentioned_asset_ids=[])


def device_answer(screen_id: str, choice: str = "PRN-0111-P2") -> Answer:
    return Answer(
        screen_id=screen_id, action="submit", entries=[AnswerEntry(question_id="q1", kind="choice", choice_id=choice)]
    )


async def test_complete_ticket_asks_nothing(checkpointer: Any, platform: LocalPlatform) -> None:
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    script_loop_two(transport, handover_diagnosis())
    runner = make_runner(checkpointer, platform, transport)
    run_id = await start(runner, "INC-00316", RunMode.ONE_PASS)
    state = await runner.state(run_id)
    assert state is not None and state.record.complete and state.record.completed_how == "from_ticket"
    assert state.diagnosis is not None and state.route == "end"
    assert (await run_row(run_id)).status == "completed"
    assert state.lookups is not None and state.lookups.priority == "P2"
    assert state.lookups.device_status is not None and not state.lookups.device_status.available


async def test_question_pause_and_resume_repeats_no_call(checkpointer: Any, platform: LocalPlatform) -> None:
    transport = ScriptedTransport(
        {
            ("understand", 1): [tool_turn(tool_call("ask_store_manager", WHICH_PRINTER))],
            ("understand", 2): [json_answer(FORM_162)],
        }
    )
    script_loop_two(transport, handover_diagnosis())
    runner = make_runner(checkpointer, platform, transport)
    run_id = await start(runner, "INC-00162")
    screen = await open_screen(run_id)
    assert screen.kind == "question"
    assert [c["asset_id"] for c in screen.payload["questions"][0]["choices"]] == ["PRN-0111-P1", "PRN-0111-P2"]
    assert (await run_row(run_id)).status == "waiting_store"
    before = await counts(run_id)
    assert before["llm"] == 1

    await runner.answer(run_id, device_answer(screen.screen_id), wait=True)
    after = await counts(run_id)
    assert transport.count("understand") == 2  # only the next turn, the first is not repeated
    assert after["lookups"] > before["lookups"]  # device lookups ran again for the chosen printer
    state = await runner.state(run_id)
    assert state is not None and state.record.complete and state.record.completed_how == "after_questions"
    assert state.lookups is not None and state.lookups.device is not None
    assert state.lookups.device.asset_id == "PRN-0111-P2"
    assert state.record.rounds[0].answers[0]["answer"] == "receipt printer, EpsonTM-T88VI (PRN-0111-P2)"

    with pytest.raises(StaleAnswerError):
        await runner.answer(run_id, device_answer(screen.screen_id), wait=True)


async def test_service_restart_while_a_question_waits(checkpointer: Any, platform: LocalPlatform) -> None:
    import os

    from agent_suite.engine.runner import open_checkpointer

    transport = ScriptedTransport(
        {
            ("understand", 1): [tool_turn(tool_call("ask_store_manager", WHICH_PRINTER))],
            ("understand", 2): [json_answer(FORM_162)],
        }
    )
    script_loop_two(transport, handover_diagnosis())
    run_id = await start(make_runner(checkpointer, platform, transport), "INC-00162")
    screen = await open_screen(run_id)
    async with open_checkpointer(os.environ["DATABASE_URL"]) as fresh:  # a new process would open its own
        restarted = make_runner(fresh, platform, transport)
        await restarted.answer(run_id, device_answer(screen.screen_id), wait=True)
        state = await restarted.state(run_id)
    assert state is not None and state.record.complete


async def test_one_pass_ask_does_not_pause(checkpointer: Any, platform: LocalPlatform) -> None:
    transport = ScriptedTransport(
        {
            ("understand", 1): [tool_turn(tool_call("ask_store_manager", WHICH_PRINTER))],
            ("understand", 2): [json_answer(understand_form(device_asset_id="", device=fact("unknown", "none")))],
        }
    )
    script_loop_two(transport, handover_diagnosis())
    runner = make_runner(checkpointer, platform, transport)
    run_id = await start(runner, "INC-00162", RunMode.ONE_PASS)
    async with get_sessionmaker()() as session:
        rounds = list(await session.scalars(select(QuestionRoundRow).where(QuestionRoundRow.run_id == run_id)))
    assert [r.mode for r in rounds] == ["would_ask"]
    state = await runner.state(run_id)
    assert state is not None and state.diagnosis is not None and not state.record.complete
    second_turn = transport.calls[1][2]["messages"][-1]["content"][0]["content"]
    assert "No one can answer" in second_turn


async def test_need_person_on_a_question_screen_goes_to_l1(checkpointer: Any, platform: LocalPlatform) -> None:
    transport = ScriptedTransport({("understand", 1): [tool_turn(tool_call("ask_store_manager", WHICH_PRINTER))]})
    runner = make_runner(checkpointer, platform, transport)
    run_id = await start(runner, "INC-00162")
    screen = await open_screen(run_id)
    await runner.answer(run_id, Answer(screen_id=screen.screen_id, action="need_person"), wait=True)
    state = await runner.state(run_id)
    assert state is not None and state.route == "l1_wait" and state.handed_over
    assert state.outcome is not None and "L1 person" in state.outcome.reason
    assert transport.count() == 1


async def test_answer_offering_an_unknown_choice_is_refused(checkpointer: Any, platform: LocalPlatform) -> None:
    from agent_suite.domain.exceptions import ValidationFailedError

    transport = ScriptedTransport({("understand", 1): [tool_turn(tool_call("ask_store_manager", WHICH_PRINTER))]})
    runner = make_runner(checkpointer, platform, transport)
    run_id = await start(runner, "INC-00162")
    screen = await open_screen(run_id)
    with pytest.raises(ValidationFailedError):
        await runner.answer(run_id, device_answer(screen.screen_id, choice="p9"), wait=True)
    assert (await open_screen(run_id)).screen_id == screen.screen_id


async def test_sixth_round_is_refused_and_the_ticket_goes_to_l1(checkpointer: Any, platform: LocalPlatform) -> None:
    def ask(fact_name: str) -> dict[str, Any]:
        return {"questions": [{"fact": fact_name, "device_type": "", "suggestion": ""}], "settled_device": ""}

    incomplete = understand_form(error=fact("unknown", "none"), steps_tried=fact("unknown", "none"))
    transport = ScriptedTransport(
        {
            ("understand", 1): [tool_turn(tool_call("ask_store_manager", WHICH_PRINTER))],
            ("understand", 2): [tool_turn(tool_call("ask_store_manager", ask("problem")))],
            ("understand", 3): [tool_turn(tool_call("ask_store_manager", ask("steps_tried")))],
            ("understand", 4): [tool_turn(tool_call("ask_store_manager", ask("error")))],
            ("understand", 5): [tool_turn(tool_call("ask_store_manager", ask("impact")))],
            ("understand", 6): [tool_turn(tool_call("ask_store_manager", ask("error")))],
            ("understand", 7): [json_answer(incomplete)],
        }
    )
    runner = make_runner(checkpointer, platform, transport)
    run_id = await start(runner, "INC-00162")
    for _ in range(5):
        screen = await open_screen(run_id)
        assert len(screen.payload["questions"]) == 1  # one question per screen
        entries = [AnswerEntry(question_id=q["id"], kind="not_sure") for q in screen.payload["questions"]]
        await runner.answer(run_id, Answer(screen_id=screen.screen_id, action="submit", entries=entries), wait=True)
    state = await runner.state(run_id)
    assert state is not None
    assert state.question_rounds_used == 5
    seventh_turn_input = transport.calls[6][2]["messages"][-1]["content"]
    assert any("limit of question rounds" in block.get("content", "") for block in seventh_turn_input)
    assert (
        state.route == "l1_wait"
        and state.handed_over
        and state.outcome is not None
        and state.outcome.kind == "record_incomplete"
    )


async def test_unanswered_question_screen_expires_after_15_minutes(checkpointer: Any, platform: LocalPlatform) -> None:
    clock = FakeClock(start=__import__("datetime").datetime.now(__import__("datetime").UTC))
    transport = ScriptedTransport({("understand", 1): [tool_turn(tool_call("ask_store_manager", WHICH_PRINTER))]})
    runner = make_runner(checkpointer, platform, transport, clock=clock)
    run_id = await start(runner, "INC-00162")
    await open_screen(run_id)
    assert await runner.sweep_expired() == 0
    clock.advance(timedelta(minutes=16).total_seconds())
    assert await runner.sweep_expired() >= 1
    state = await runner.state(run_id)
    assert state is not None and state.route == "l1_wait" and state.handed_over and state.outcome is not None
    assert "15 minutes" in state.outcome.reason


async def test_no_prompt_holds_the_submitters_name_or_phone(checkpointer: Any, platform: LocalPlatform) -> None:
    from tests.helpers import insert_ticket

    ticket_id = await insert_ticket(
        submitted_by="Priya Private",
        contact_phone="+91-91234-56789",
        description="Printer offline. Call me on +91-98888-77777 or mail priya@example.com.",
    )
    transport = ScriptedTransport({("understand", 1): [json_answer(understand_form())]})
    script_loop_two(transport, handover_diagnosis())
    await start(make_runner(checkpointer, platform, transport), ticket_id, RunMode.ONE_PASS)
    assert transport.count() == 6  # Understand, two Diagnose calls, two writers and Check all ran
    sent = json.dumps([params for _, _, params in transport.calls])
    for secret in ("Priya Private", "91234-56789", "98888-77777", "priya@example.com"):
        assert secret not in sent
    assert "[phone hidden]" in sent and "[email hidden]" in sent


async def test_one_question_per_screen_and_the_confirmed_printers_own_lights(
    checkpointer: Any, platform: LocalPlatform
) -> None:
    """A form ticket names no device. The agent asks the device first; once the store manager confirms the
    store's only printer, the next screen asks what they see with that printer's lights from its spec sheet, and
    Decide judges the confirmed printer, not the empty device of the ticket."""
    ticket_id = await insert_ticket(
        asset_id="", system_version="", category="", subcategory="", priority="", source="form"
    )
    device_first = {
        "questions": [{"fact": "device", "device_type": "Receipt Printer", "suggestion": ""}],
        "settled_device": "",
    }
    then_error = {"questions": [{"fact": "error", "device_type": "", "suggestion": ""}], "settled_device": ""}
    form = understand_form(device_asset_id="PRN-0048-P1", device=fact("known", "store_answer"))
    transport = ScriptedTransport(
        {
            ("understand", 1): [tool_turn(tool_call("ask_store_manager", device_first))],
            ("understand", 2): [tool_turn(tool_call("ask_store_manager", then_error))],
            ("understand", 3): [json_answer(form)],
        }
    )
    script_loop_two(transport, handover_diagnosis())
    runner = make_runner(checkpointer, platform, transport)
    run_id = await start(runner, ticket_id)

    first = await open_screen(run_id)
    assert first.payload["title"] == "A quick question about your problem"
    [device_question] = first.payload["questions"]
    assert device_question["text"].startswith("Is this the device with the problem")
    assert device_question["choices"][0]["asset_id"] == "PRN-0048-P1"
    await runner.answer(run_id, device_answer(first.screen_id, choice="PRN-0048-P1"), wait=True)

    second = await open_screen(run_id)
    [error_question] = second.payload["questions"]
    assert [c["id"] for c in error_question["choices"]] == [
        "green_steady",
        "orange_steady",
        "orange_blinking",
        "red_steady",
        "red_blinking",
    ]  # the Epson spec sheet's lights, because the printer is now confirmed
    answer = Answer(
        screen_id=second.screen_id,
        action="submit",
        entries=[AnswerEntry(question_id="q1", kind="choice", choice_id="red_steady")],
    )
    await runner.answer(run_id, answer, wait=True)

    state = await runner.state(run_id)
    assert state is not None and state.lookups is not None and state.decision is not None
    assert state.lookups.device is not None and state.lookups.device.asset_id == "PRN-0048-P1"
    assert not any("failed the asset check" in reason for reason in state.decision.reasons)


async def test_a_typed_answer_that_settles_the_device_gives_the_next_question_its_lights(
    checkpointer: Any, platform: LocalPlatform
) -> None:
    """From a manual test: the ticket named the till, and the store manager typed "we just have one printer"
    instead of confirming the printer. The agent settles on the printer with its next question, so the next
    screen shows that Epson printer's lights, and the light answer keeps its spec sheet row for Diagnose."""
    ticket_id = await insert_ticket(
        asset_id="POS-0048-T1", system_version="", category="", subcategory="", priority="", source="form"
    )
    device_first = {
        "questions": [{"fact": "device", "device_type": "Receipt Printer", "suggestion": "PRN-0048-P1"}],
        "settled_device": "",
    }
    then_error = {
        "questions": [{"fact": "error", "device_type": "", "suggestion": ""}],
        "settled_device": "PRN-0048-P1",
    }
    form = understand_form(device_asset_id="PRN-0048-P1", device=fact("known", "store_answer"))
    transport = ScriptedTransport(
        {
            ("understand", 1): [tool_turn(tool_call("ask_store_manager", device_first))],
            ("understand", 2): [tool_turn(tool_call("ask_store_manager", then_error))],
            ("understand", 3): [json_answer(form)],
        }
    )
    script_loop_two(transport, handover_diagnosis())
    runner = make_runner(checkpointer, platform, transport)
    run_id = await start(runner, ticket_id)

    first = await open_screen(run_id)
    typed = AnswerEntry(question_id="q1", kind="other", text="I dont know the name, we just have one printer")
    await runner.answer(run_id, Answer(screen_id=first.screen_id, action="submit", entries=[typed]), wait=True)

    second = await open_screen(run_id)
    [error_question] = second.payload["questions"]
    assert "red_steady" in [c["id"] for c in error_question["choices"]]  # the Epson's own lights, not the till's
    red = AnswerEntry(question_id="q1", kind="choice", choice_id="red_steady")
    await runner.answer(run_id, Answer(screen_id=second.screen_id, action="submit", entries=[red]), wait=True)

    state = await runner.state(run_id)
    assert state is not None
    source = state.record.rounds[1].answers[0]["source"]
    assert source["doc_id"] == "system-specs/epson-printer.md" and source["row"] == "Red Solid Error condition"
