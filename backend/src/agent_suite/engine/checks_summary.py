"""The checks summary on every ticket: each check of the run with its result, so L1
can see at a glance how far to trust the package."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_suite.db.models import LlmCallRow
from agent_suite.domain.models import CheckLine, ChecksSummary, LookupContext
from agent_suite.engine.state import WorkflowState


def _check_line(state: WorkflowState) -> CheckLine:
    drafts = state.drafts
    if drafts.check_state == "passed":
        result = "passed after one retry" if state.check_retried else "passed at once"
        return CheckLine(name="Check", result=result, ok=True)
    if drafts.check_state == "store_passed":
        return CheckLine(
            name="Check",
            result="passed the store's reply and steps; the L1 note or handoff was rejected, see its reasons",
            ok=False,
        )
    if drafts.check_state == "rejected":
        return CheckLine(name="Check", result="rejected twice; the drafts are marked as rejected", ok=False)
    if drafts.check_state == "not_checked":
        return CheckLine(name="Check", result="could not run; the drafts are not checked", ok=False)
    return CheckLine(name="Check", result="not run", ok=False)


def asset_check_line(lookups: LookupContext | None) -> CheckLine | None:
    """The asset check L1 reads: the device the ticket named, and the device settled later if it is another one."""
    if lookups is None or lookups.ticket_asset_check is None:
        return None
    named = lookups.ticket_asset_check
    later = lookups.device_check if lookups.device_check and lookups.device_check.asset_id != named.asset_id else None
    if later is None:
        if not named.asset_id:
            return CheckLine(name="Asset check", result="no device named in the ticket or confirmed", ok=False)
        return CheckLine(name="Asset check", result=named.reason or "passed", ok=named.valid)
    later_result = f"{later.asset_id} confirmed by the store manager: {later.reason or 'passed'}"
    if not named.asset_id:
        return CheckLine(name="Asset check", result=f"no device named in the ticket; {later_result}", ok=later.valid)
    return CheckLine(
        name="Asset check",
        result=f"{named.asset_id} named in the ticket: {named.reason}; {later_result}",
        ok=named.valid and later.valid,
    )


def retrieval_line(state: WorkflowState) -> CheckLine | None:
    """The retrieval bar tests the best match, and Diagnose may rest the plan on another runbook, so the line names
    both: the best match, and the runbook in use with its place among the matches."""
    if state.search is None:
        return None
    matches = [hit.doc_id for hit in state.search.hits]
    best = matches[0] if matches else "none"
    used = state.diagnosis.primary_runbook.strip() if state.diagnosis else ""
    place = next((n for n, doc_id in enumerate(matches, start=1) if used and doc_id.endswith(used)), 0)
    result = f"{'passed' if state.retrieval_passes_bar else 'not passed'}; best match {best}"
    if used and place != 1:
        where = f"match {place} of {len(matches)}" if place else "not among the matches of the first search"
        result += f"; the diagnosis uses {used} ({where})"
    return CheckLine(name="Retrieval bar", result=result, ok=state.retrieval_passes_bar)


def build_checks_summary(state: WorkflowState, limit_notes: list[str]) -> ChecksSummary:
    lines: list[CheckLine] = []
    lookups = state.lookups
    asset_line = asset_check_line(lookups)
    if asset_line is not None:
        lines.append(asset_line)
    record = state.record
    how = {
        "from_ticket": "complete from the ticket",
        "after_questions": "complete after questions",
        "not_complete": "not complete; missing " + ", ".join(record.missing_facts),
    }.get(record.completed_how, "not checked")
    lines.append(CheckLine(name="Ticket record", result=how, ok=record.complete))
    retrieval = retrieval_line(state)
    if retrieval is not None:
        lines.append(retrieval)
    if state.plan_check is not None:
        pc = state.plan_check
        result = f"{pc.refs_grounded} of {pc.refs_checked} plan sources found in the runbook"
        result += "" if pc.valid else f"; the plan failed the validator ({len(pc.problems)} problem(s))"
        lines.append(CheckLine(name="Plan grounding", result=result, ok=pc.valid))
    lines.append(_check_line(state))
    if state.handoff is not None:
        handoff = state.handoff
        result = "all four fields" if handoff.complete else "missing " + ", ".join(handoff.missing_fields)
        lines.append(CheckLine(name="Handoff fields", result=result, ok=handoff.complete))
    lines.append(
        CheckLine(name="Limits and fallbacks", result="; ".join(limit_notes) or "none hit", ok=not limit_notes)
    )
    return ChecksSummary(lines=lines)


async def limit_notes(sessionmaker: async_sessionmaker[AsyncSession], run_id: str) -> list[str]:
    async with sessionmaker() as session:
        rows = (
            await session.execute(
                select(LlmCallRow.step, LlmCallRow.outcome, LlmCallRow.fallback_model).where(
                    LlmCallRow.run_id == run_id
                )
            )
        ).all()
    notes: list[str] = []
    for step, outcome, fallback in rows:
        if fallback:
            notes.append(f"{step}: answered by the refusal fallback ({fallback})")
        if outcome in {"capped", "cut_off", "schema_error"}:
            notes.append(f"{step}: {outcome.replace('_', ' ')}")
    return sorted(set(notes))
