"""Step 6, Check (code checks, then one model call as a judge): is the step we are about to take right?

Check is a judge, not an agent. It has a clean context, so it sees none of the reasoning behind what it tests:
it gets the ticket's own fields, the ticket record, the decision, the plan, the drafts, the whole runbook and the
rules in one message, and returns only the CheckResult. When a code check finds a blocker in a text for the store
the judge is not called, because the run goes back anyway. A rejection sends the run back to Diagnose once (to
Write on the not-IT path); a second failure of loop 2 on one plan sends the ticket to L1 with the drafts marked as
rejected.

The store's texts and the plan are judged apart from the texts only staff read (the L1 note and the handoff for
L2). When every blocker is in a staff text, the store still gets its checked reply and steps, and L1 gets the
note marked as rejected with the reasons: a fault in a text for staff never takes the steps away from the store.
Nothing written by a model reaches the store unless Check passed it.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import update

from agent_suite.db.models import RunRow
from agent_suite.domain.models import CheckResult, Issue, KbDocument
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.guardrails.grounding import asset_ids_in, check_handoff, check_texts
from agent_suite.engine.handoff import build_handoff
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.nodes.decide import fetch_documents, loop_two_failed
from agent_suite.engine.nodes.lookups import tool_context
from agent_suite.engine.state import WorkflowState
from agent_suite.engine.views import as_block, lookups_view, session_view, ticket_fields_view
from agent_suite.services.llm_gateway import LlmRequest, StepMeter
from agent_suite.services.prompts import load_prompt

# The check states under which the store's texts and steps may reach the store.
STORE_PASSED = ("passed", "store_passed")
# Where a text only staff read starts. Anything else, or anything unclear, counts as a text for the store.
STAFF_TEXTS = ("l1 note", "handoff", "l2 handoff", "l2")


def is_staff_text(where: str) -> bool:
    return where.strip().lower().startswith(STAFF_TEXTS)


def store_blockers(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.severity == "blocker" and not is_staff_text(i.where)]


def draft_texts(state: WorkflowState) -> dict[str, str]:
    drafts = state.drafts
    texts: dict[str, str] = {}
    if drafts.store_message:
        texts["store message"] = drafts.store_message.text
    if drafts.l1_note:
        note = drafts.l1_note
        texts["L1 note"] = "\n\n".join(
            [
                note.what_the_store_reported,
                note.what_the_assistant_found,
                *note.what_was_done,
                *note.still_open,
                note.recommendation,
            ]
        )
    if drafts.handoff_text:
        texts["handoff"] = f"{drafts.handoff_text.summary}\n\n{drafts.handoff_text.recommendation}"
    return texts


def sources(state: WorkflowState, docs: dict[str, KbDocument]) -> list[str]:
    ticket = state.ticket
    parts = [ticket.subject, ticket.description] if ticket else []
    parts.extend(
        json.dumps(r.model_dump(), default=str, ensure_ascii=False) for r in state.record.rounds
    )  # questions, choices, answers
    if state.record.form:
        parts.extend(state.record.form.error_texts)
    if state.lookups:
        parts.append(json.dumps(lookups_view(state.lookups), default=str, ensure_ascii=False))
    if state.diagnosis and state.diagnosis.plan:
        parts.append(json.dumps(state.diagnosis.plan.model_dump(), ensure_ascii=False))
    if state.decision:
        parts.append(json.dumps(state.decision.model_dump(mode="json"), ensure_ascii=False))
    # The handoff's four fields are built by code from the record, so a text may quote them as they are.
    built = build_handoff(state.record, state.lookups)
    parts.extend([built.error_text, built.store_impact, *built.steps_tried])
    if state.automation:
        parts.append(json.dumps(state.automation, default=str, ensure_ascii=False))
    if state.closing_kind:
        # The closing writers are told how the session ended, in code's own words, and what the store answered.
        parts.append(json.dumps(session_view(state.guided, state.automation), default=str, ensure_ascii=False))
    parts.extend(doc.content for doc in docs.values())
    return parts


def known_assets(state: WorkflowState) -> set[str]:
    assets: set[str] = set()
    if state.ticket:
        assets |= asset_ids_in(f"{state.ticket.asset_id} {state.ticket.subject} {state.ticket.description}")
    if state.lookups:
        assets |= {a.asset_id for a in state.lookups.store_assets}
    return assets


def judge_message(state: WorkflowState, runbook: KbDocument | None, code_issues: list[Issue]) -> dict[str, Any]:
    """Every fact a writer may use is in here too, or a true sentence would look unsupported. A test compares the
    two. What the writers do not get either, such as the ticket's description, stays out."""
    diagnosis, decision = state.diagnosis, state.decision
    assert decision is not None
    proposal = None
    if diagnosis is not None:
        proposal = diagnosis.model_dump(
            include={
                "likely_cause",
                "primary_runbook",
                "evidence",
                "steps_already_tried",
                "missing_facts",
                "should_escalate",
                "first_move",
                "ask",
                "l1_recommendation",
            }
        )
    drafts = state.drafts
    blocks = [
        as_block("ticket", ticket_fields_view(state.ticket)),
        as_block(
            "ticket_record",
            {
                "form": state.record.form.model_dump() if state.record.form else None,
                "complete": state.record.complete,
                "completed_how": state.record.completed_how,
                "missing_facts": state.record.missing_facts,
                "question_rounds": [{"mode": r.mode, "answers": r.answers} for r in state.record.rounds],
            },
        ),
        as_block("lookups", lookups_view(state.lookups) if state.lookups else {}),
        as_block("proposal", proposal),
        as_block("decision", {"run_mode": state.mode.value, **decision.model_dump()}),
        as_block("plan", diagnosis.plan.model_dump() if diagnosis and diagnosis.plan else None),
        as_block(
            "drafts",
            {
                "store_message": drafts.store_message.text if drafts.store_message else "",
                "l1_note": drafts.l1_note.model_dump() if drafts.l1_note else None,
                "handoff": state.handoff.model_dump() if state.handoff else None,
            },
        ),
        as_block(
            "code_checks",
            {
                "plan_validator": state.plan_check.model_dump() if state.plan_check else None,
                "issues": [i.model_dump() for i in code_issues],
            },
        ),
    ]
    if state.closing_kind:
        blocks.append(as_block("guided_session", session_view(state.guided, state.automation)))
    if runbook is not None:
        blocks.append(f'<runbook doc_id="{runbook.doc_id}">\n{runbook.content}\n</runbook>')
    else:
        blocks.append("<runbook>No runbook applies to this ticket.</runbook>")
    return {"role": "user", "content": [{"type": "text", "text": b} for b in blocks]}


async def record_first_reply(state: WorkflowState, deps: RunDeps) -> None:
    """Time to the first checked reply: the agent's working time until Check first passes the store's reply."""
    elapsed_ms = int((deps.clock.monotonic() - deps.stretch_started) * 1000)
    async with deps.sessionmaker() as session:
        await session.execute(
            update(RunRow)
            .where(RunRow.run_id == state.run_id, RunRow.first_reply_working_ms.is_(None))
            .values(first_reply_working_ms=RunRow.agent_working_ms + elapsed_ms, first_reply_ready_at=deps.clock.now())
        )
        await session.commit()


@step_node("check")
async def check(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    diagnosis = state.diagnosis
    doc_ids = [diagnosis.primary_runbook, *diagnosis.supporting_docs] if diagnosis else []
    docs = await fetch_documents(deps.tools(tool_context(state)), doc_ids)
    wanted = diagnosis.primary_runbook if diagnosis else ""
    runbook = next((d for d in docs.values() if wanted and d.doc_id.endswith(wanted)), None)
    code_issues = [
        *check_texts(draft_texts(state), sources=sources(state, docs), known_assets=known_assets(state)),
        *check_handoff(state.handoff),
    ]
    attempt = state.check_attempts + 1
    # plan_attempts is 1 only while this plan is on its one retry; it goes back to 0 for a new question or path. The
    # plan validator can use up that retry too, so a retry counts as Check's only when Check rejected the last time.
    retried = state.plan_attempts > 0 and state.check_result is not None and not state.check_result.passed
    if store_blockers(code_issues):
        result = CheckResult(passed=False, issues=code_issues, steps_checked=0, steps_grounded=0)
        judged = False
    else:
        settings = deps.config.step("check")
        request = LlmRequest(
            step="check",
            call_no=attempt,
            prompt=load_prompt("check", settings.prompt_version),
            messages=[judge_message(state, runbook, code_issues)],
            output_model=CheckResult,
        )
        response = await deps.gateway.call(request, deps.budget(state.run_id, "check", meter))
        assert isinstance(response.parsed, CheckResult)
        verdict = response.parsed
        issues = [*code_issues, *verdict.issues]
        # A code blocker in a staff text still counts: the judge was called only to read the store's side.
        passed = verdict.passed and not any(i.severity == "blocker" for i in issues)
        result = verdict.model_copy(update={"passed": passed, "issues": issues})
        judged = True

    update_: dict[str, Any] = {
        "check_result": result,
        "check_attempts": attempt,
        "check_retried": retried,
        DETAIL: {"judged": judged, "issues": [i.model_dump() for i in result.issues]},
    }
    if result.passed:
        await record_first_reply(state, deps)
        drafts = state.drafts.model_copy(update={"check_state": "passed", "check_issues": result.issues})
        how = "after a retry" if retried else "at once"
        return {**update_, "drafts": drafts, "route": "act", SUMMARY: f"Check passed {how}"}

    blockers = [i for i in result.issues if i.severity == "blocker"]
    if judged and blockers and not store_blockers(result.issues):
        # Only the L1 note or the handoff failed: the store's reply and steps passed and go ahead.
        await record_first_reply(state, deps)
        drafts = state.drafts.model_copy(update={"check_state": "store_passed", "check_issues": result.issues})
        return {
            **update_,
            "drafts": drafts,
            "route": "act",
            SUMMARY: "Check passed the store's texts and steps; the L1 note or handoff was rejected (marked for L1)",
        }

    problems = [f"{i.where}: {i.problem}" for i in result.issues if i.severity == "blocker"] or [
        i.problem for i in result.issues
    ]
    drafts = state.drafts.model_copy(update={"check_issues": result.issues})
    if state.plan_attempts == 0:
        back_to = "diagnose" if diagnosis is not None else "write"
        return {
            **update_,
            "drafts": drafts,
            "plan_attempts": 1,
            "diagnose_feedback": [f"Check: {p}" for p in problems],
            "route": back_to,
            SUMMARY: f"Check rejected ({len(problems)} issue(s)); back to {back_to.capitalize()} once",
        }
    failed = loop_two_failed(state.model_copy(update={"drafts": drafts}), [f"Check: {p}" for p in problems])
    return {**update_, **failed, SUMMARY: "Check rejected a second time: the ticket goes to L1 marked as rejected"}
