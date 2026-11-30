"""Step 7, Act (code): what happens after Check, according to the final move.

In a one-pass run nobody is on screen: the run ends here with the full case record (the ticket record, the
diagnosis, the decision, the checked drafts, the handoff and the checks summary). It opens no session, runs no
closing pass and changes nothing on the ticket, so the same sample ticket can be scored again and again.

In an interactive run Act posts the checked first reply and then opens the guided session (guide or the
approved fix), shows the move ask on a question screen, shows the no-runbook screen, or hands over to L1.
"""

from __future__ import annotations

from typing import Any

from agent_suite.domain.models import Outcome, QuestionRoundRecord, RunMode
from agent_suite.engine.checks_summary import build_checks_summary, limit_notes
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.guardrails.question_check import as_ask_facts, build_questions
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.nodes.check import STORE_PASSED
from agent_suite.engine.nodes.guided import start_session
from agent_suite.engine.nodes.lookups import tool_context
from agent_suite.engine.nodes.understand_tools import save_round
from agent_suite.engine.state import PendingAsk, WorkflowState
from agent_suite.services.llm_gateway import StepMeter


def move_ask(state: WorkflowState, deps: RunDeps) -> dict[str, Any]:
    """Diagnose's one question goes through the same question screen; it is not one of the three rounds and it
    counts as the one change of path. Like Understand's, its wording and choices are written by code from the fact
    it names, so no model text reaches the screen."""
    assert state.diagnosis is not None
    round_no = len(state.record.rounds) + 1
    built = build_questions(
        as_ask_facts(state.diagnosis.ask[:1]),
        lookups=state.lookups,
        record=state.record,
        already_answered=set(),
        max_questions=1,
        max_choices=deps.config.limits.choices_max,
    )
    questions = built.kept
    screen_id = f"{state.run_id}-S{state.screen_seq + 1}"
    round_record = QuestionRoundRecord(
        round_no=round_no, questions=questions, mode="asked", from_step="diagnose", screen_id=screen_id
    )
    return {
        "pending_ask": PendingAsk(round_no=round_no, questions=questions, from_step="diagnose"),
        "record": state.record.model_copy(update={"rounds": [*state.record.rounds, round_record]}),
        "ask_move_used": True,
        "guided": state.guided.model_copy(update={"path_changes": state.guided.path_changes + 1}),
        "plan_attempts": 0,
        "route": "ask",
    }


@step_node("act")
async def act(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    decision = state.decision
    assert decision is not None
    checks = build_checks_summary(state, await limit_notes(deps.sessionmaker, state.run_id))
    if state.mode == RunMode.ONE_PASS:
        outcome = state.outcome or Outcome(
            kind=f"{state.mode.value}_{decision.final_move}",
            reason="; ".join(decision.reasons[:3]),
            recommendation=decision.l1_recommendation,
        )
        outcome = outcome.model_copy(update={"note": f"routing {decision.routing_label}"})
        return {
            "checks": checks,
            "outcome": outcome,
            "route": "end",
            SUMMARY: f"Case record ready: {decision.final_move}, routing {decision.routing_label}",
            DETAIL: {"checks": checks.model_dump(), "outcome": outcome.model_dump()},
        }

    move = decision.final_move
    if state.outcome is not None and state.outcome.kind == "loop_two_failed":
        return {"checks": checks, "route": "handover", SUMMARY: "Loop 2 failed twice: the ticket goes to L1"}
    if move == "hand_to_l1":
        outcome = Outcome(
            kind="handover_recommended" if decision.l1_recommendation != "no_runbook" else "no_runbook",
            reason="; ".join(decision.reasons[:3]),
            recommendation=decision.l1_recommendation,
        )
        route = "no_runbook" if decision.l1_recommendation == "no_runbook" else "handover"
        return {"checks": checks, "outcome": outcome, "route": route, SUMMARY: f"Hand over to L1 ({outcome.kind})"}

    store_message = state.drafts.store_message
    if store_message is not None and state.drafts.check_state in STORE_PASSED:
        await deps.platform.post_comment(
            state.ticket_id, "AI Assistant", store_message.text, key=f"{state.run_id}:reply:{state.diagnose_passes}"
        )
        await deps.tools(tool_context(state)).record_external(
            "act", "post_comment", {"to": "store"}, store_message.text[:120]
        )
    if move == "ask":
        update = move_ask(state, deps)
        await save_round(deps, state, update["record"].rounds[-1])
        return {"checks": checks, **update, SUMMARY: "One question for the store manager from Diagnose"}
    update = start_session(state, deps)
    return {"checks": checks, **update, SUMMARY: f"Opened the guided session ({move})"}
