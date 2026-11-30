"""The impact level the ticket's own words show (decided on 26 November 2026).

The Understand agent names the level and copies the words that show it. Code uses the level only when those words are
in the ticket. The base priority comes from the store manager's choice first, then the ticket's own priority, then the
level of the ticket's words, then P3. A critical level from the ticket's words is an escalation trigger, like a choice.
"""

from __future__ import annotations

from typing import Any

from agent_suite.domain.models import RunMode, UnderstandForm
from agent_suite.engine.priority import (
    DEFAULT_SOURCE,
    STORE_ANSWER,
    TICKET_FIELD,
    TICKET_WORDS,
    base_reason,
    impact_from_ticket,
)
from agent_suite.engine.screens import Answer, AnswerEntry
from agent_suite.engine.state import WorkflowState
from agent_suite.services.platform.local import LocalPlatform
from tests.e2e.harness import make_runner, open_screen, start
from tests.fakes import ScriptedTransport, json_answer, tool_call, tool_turn
from tests.forms import fact, understand_form
from tests.helpers import insert_ticket
from tests.plans import handover_diagnosis, script_loop_two

# insert_ticket opens the ticket at 13:06 UTC, which is 18:36 in India: peak hours, one level up.
PRINTING = (
    "We have one printer in our store. The whole store is impacted, we are not able to print a single ticket. "
    "We restarted it and checked the cable."
)
QUOTE = "we are not able to print a single ticket"
PAYMENTS = "None of our three tills can take card payments since this morning. We restarted them."


def impact_form(level: str, quote: str, **overrides: Any) -> UnderstandForm:
    return understand_form(impact_level=level, impact_quote=quote, store_impact="The store cannot print.", **overrides)


async def one_pass(checkpointer: Any, platform: LocalPlatform, ticket_id: str, form: UnderstandForm) -> WorkflowState:
    transport = ScriptedTransport({("understand", 1): [json_answer(form)]})
    script_loop_two(transport, handover_diagnosis())
    runner = make_runner(checkpointer, platform, transport)
    run_id = await start(runner, ticket_id, RunMode.ONE_PASS)
    state = await runner.state(run_id)
    assert state is not None and state.lookups is not None and state.decision is not None
    return state


def test_a_level_counts_only_with_the_tickets_own_words() -> None:
    assert impact_from_ticket("high", QUOTE, "Printer", PRINTING) == "high"
    assert impact_from_ticket("high", "We Are  NOT able to print a single ticket.", "Printer", PRINTING) == "high"
    assert impact_from_ticket("high", "the store cannot print", "Printer", PRINTING) == ""  # not the ticket's words
    assert impact_from_ticket("high", "single ticket", "Printer", PRINTING) == ""  # too short to show a level
    assert impact_from_ticket("unknown", QUOTE, "Printer", PRINTING) == ""
    assert impact_from_ticket("urgent", QUOTE, "Printer", PRINTING) == ""


def test_a_form_saved_before_the_impact_level_reads_as_unknown() -> None:
    saved = understand_form().model_dump()
    del saved["impact_level"], saved["impact_quote"]
    form = UnderstandForm.model_validate(saved)
    assert form.impact_level == "unknown" and form.impact_quote == ""


def test_the_reason_names_where_the_base_came_from() -> None:
    assert base_reason(STORE_ANSWER, "") == "the store manager's impact answer"
    assert base_reason(TICKET_FIELD, "") == "the ticket's own priority"
    assert base_reason(TICKET_WORDS, QUOTE) == f'the ticket\'s words "{QUOTE}"'
    assert base_reason(DEFAULT_SOURCE, "") == "the default"


async def test_the_tickets_words_set_the_base_priority(checkpointer: Any, platform: LocalPlatform) -> None:
    ticket_id = await insert_ticket(priority="", description=PRINTING)
    state = await one_pass(checkpointer, platform, ticket_id, impact_form("high", QUOTE))
    lookups = state.lookups
    assert lookups is not None and state.decision is not None
    assert (lookups.impact_level, lookups.impact_level_source, lookups.impact_quote) == ("high", TICKET_WORDS, QUOTE)
    assert (lookups.base_priority, lookups.base_priority_source) == ("P2", TICKET_WORDS)
    assert lookups.priority == "P1" and "peak hours: one level up" in lookups.priority_overrides
    assert any(f'set by the ticket\'s words "{QUOTE}"' in reason for reason in state.decision.reasons)
    assert not state.decision.urgent  # high is not an escalation trigger


async def test_a_level_without_the_tickets_words_is_not_used(checkpointer: Any, platform: LocalPlatform) -> None:
    ticket_id = await insert_ticket(priority="", description=PRINTING)
    state = await one_pass(checkpointer, platform, ticket_id, impact_form("high", "the store cannot print"))
    lookups = state.lookups
    assert lookups is not None
    assert lookups.impact_level == "" and lookups.base_priority_source == DEFAULT_SOURCE
    assert lookups.base_priority == "P3" and lookups.priority == "P2"


async def test_the_tickets_own_priority_comes_before_its_words(checkpointer: Any, platform: LocalPlatform) -> None:
    ticket_id = await insert_ticket(priority="P4", description=PRINTING)
    state = await one_pass(checkpointer, platform, ticket_id, impact_form("high", QUOTE))
    lookups = state.lookups
    assert lookups is not None
    assert (lookups.base_priority, lookups.base_priority_source) == ("P4", TICKET_FIELD)
    assert lookups.impact_level == "high"  # still known, for the escalation trigger


async def test_critical_words_are_an_escalation_trigger(checkpointer: Any, platform: LocalPlatform) -> None:
    quote = "None of our three tills can take card payments"
    ticket_id = await insert_ticket(priority="", description=PAYMENTS)
    state = await one_pass(checkpointer, platform, ticket_id, impact_form("critical", quote))
    lookups, decision = state.lookups, state.decision
    assert lookups is not None and decision is not None
    assert lookups.base_priority == "P1" and lookups.priority == "P1"
    assert "5" in decision.rules_applied and decision.urgent
    assert decision.l1_recommendation == "escalate_to_l2"
    assert any(quote in reason for reason in decision.reasons)


async def test_the_store_managers_choice_comes_first(checkpointer: Any, platform: LocalPlatform) -> None:
    ticket_id = await insert_ticket(priority="", description=PRINTING)
    ask_impact = {"questions": [{"fact": "impact", "device_type": "", "suggestion": "high"}], "settled_device": ""}
    transport = ScriptedTransport(
        {
            ("understand", 1): [tool_turn(tool_call("ask_store_manager", ask_impact))],
            ("understand", 2): [json_answer(impact_form("high", QUOTE, impact=fact("known", "store_answer")))],
        }
    )
    script_loop_two(transport, handover_diagnosis())
    runner = make_runner(checkpointer, platform, transport)
    run_id = await start(runner, ticket_id)
    screen = await open_screen(run_id)
    choices = [c["id"] for c in screen.payload["questions"][0]["choices"]]
    assert choices[0] == "high" and "low" in choices
    entry = AnswerEntry(question_id="q1", kind="choice", choice_id="low")
    await runner.answer(run_id, Answer(screen_id=screen.screen_id, action="submit", entries=[entry]), wait=True)
    state = await runner.state(run_id)
    assert state is not None and state.lookups is not None
    lookups = state.lookups
    assert (lookups.impact_level, lookups.impact_level_source) == ("low", STORE_ANSWER)
    assert (lookups.base_priority, lookups.base_priority_source) == ("P4", STORE_ANSWER)
