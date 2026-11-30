"""The numbers for one ticket and the run stats. Live runs only: a replayed run is left out
of every average. The POC measures the agent's working time, not real store or L1 time, because in the POC
those are clicks by whoever runs the demo."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_suite.db.models import LlmCallRow, RunRow, RunStepRow, ScreenRow, ToolCallRow
from agent_suite.evaluation.stats import describe
from agent_suite.services.costs import spend_by_purpose, total_spend

GUIDED_HINTS = ("guide", "approved_fix", "works_now")
NOTE = "The POC measures the agent's working time. Store and L1 time are clicks by whoever runs the demo."


async def rehearsal_runs(session: AsyncSession) -> list[RunRow]:
    """The rehearsal runs in the browser: full interactive runs that went through the closing pass."""
    runs = await live_runs(session, "demo", "interactive")
    return [r for r in runs if (r.outcome or {}).get("closing_pass")]


def run_group(run: RunRow) -> str:
    kind = str((run.outcome or {}).get("kind", ""))
    return "guided" if any(hint in kind for hint in GUIDED_HINTS) else "handover"


async def live_runs(
    session: AsyncSession, purpose: str | None = None, mode: str | None = None, run_ids: list[str] | None = None
) -> list[RunRow]:
    query = select(RunRow).where(RunRow.replayed.is_(False), RunRow.finished_at.is_not(None))
    if purpose:
        query = query.where(RunRow.purpose == purpose)
    if run_ids is not None:
        query = query.where(RunRow.run_id.in_(run_ids))
    if mode:
        query = query.where(RunRow.mode == mode)
    return list(await session.scalars(query))


async def per_run_numbers(session: AsyncSession, run: RunRow) -> dict[str, Any]:
    steps = list(await session.scalars(select(RunStepRow).where(RunStepRow.run_id == run.run_id)))
    calls = list(await session.scalars(select(LlmCallRow).where(LlmCallRow.run_id == run.run_id)))
    tools = await session.scalar(select(func.count()).select_from(ToolCallRow).where(ToolCallRow.run_id == run.run_id))
    screens = list(await session.scalars(select(ScreenRow).where(ScreenRow.run_id == run.run_id)))
    by_step: dict[str, dict[str, float]] = defaultdict(lambda: {"seconds": 0.0, "cost_usd": 0.0, "tokens": 0.0})
    for step in steps:
        entry = by_step[step.step]
        entry["seconds"] += (step.duration_ms or 0) / 1000
        entry["cost_usd"] += step.cost_usd
        entry["tokens"] += step.input_tokens + step.output_tokens + step.cache_read_tokens + step.cache_write_tokens
    return {
        "run_id": run.run_id,
        "ticket_id": run.ticket_id,
        "group": run_group(run),
        "first_reply_seconds": run.first_reply_working_ms / 1000 if run.first_reply_working_ms is not None else None,
        "first_question_seconds": run.first_question_working_ms / 1000
        if run.first_question_working_ms is not None
        else None,
        "agent_seconds": run.agent_working_ms / 1000,
        "cost_usd": run.total_cost_usd,
        "tokens": {
            "input": run.input_tokens,
            "output": run.output_tokens,
            "cache_read": run.cache_read_tokens,
            "cache_write": run.cache_write_tokens,
        },
        "by_step": {k: {kk: round(vv, 4) for kk, vv in v.items()} for k, v in by_step.items()},
        "counts": {
            "model_calls": len(calls),
            "retries": sum(1 for c in calls if c.attempt > 1),
            "tool_calls": int(tools or 0),
            "question_rounds": sum(1 for s in screens if s.kind == "question"),
            "screens": sum(1 for s in screens if s.audience == "store"),
            "human_steps": sum(1 for s in screens if s.status == "answered"),
        },
    }


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def values(key: str) -> list[float]:
        return [float(r[key]) for r in rows if r[key] is not None]

    steps: dict[str, list[dict[str, float]]] = defaultdict(list)
    for row in rows:
        for step, entry in row["by_step"].items():
            steps[step].append(entry)
    return {
        "runs": len(rows),
        "first_reply_seconds": describe(values("first_reply_seconds")),
        "first_question_seconds": describe(values("first_question_seconds")),
        "agent_seconds": describe(values("agent_seconds")),
        "cost_usd": describe(values("cost_usd")),
        "tokens": {
            k: describe([float(r["tokens"][k]) for r in rows]) for k in ("input", "output", "cache_read", "cache_write")
        },
        "by_step": {
            step: {
                "seconds": describe([e["seconds"] for e in entries]),
                "cost_usd": describe([e["cost_usd"] for e in entries]),
            }
            for step, entries in sorted(steps.items())
        },
        "counts": {
            k: describe([float(r["counts"][k]) for r in rows])
            for k in ("model_calls", "retries", "tool_calls", "question_rounds", "screens", "human_steps")
        },
    }


async def ticket_numbers(
    session: AsyncSession, purpose: str | None = None, run_ids: list[str] | None = None
) -> dict[str, Any]:
    one_pass = [await per_run_numbers(session, r) for r in await live_runs(session, purpose, "one_pass", run_ids)]
    interactive = [await per_run_numbers(session, r) for r in await rehearsal_runs(session)]
    return {
        "note": NOTE,
        "one_pass": {
            "guided": summarise([r for r in one_pass if r["group"] == "guided"]),
            "handover": summarise([r for r in one_pass if r["group"] == "handover"]),
        },
        "interactive": summarise(interactive),
    }


async def run_stats(session: AsyncSession, max_spend_usd: float) -> dict[str, Any]:
    spent = await total_spend(session)
    runs = await live_runs(session)
    statuses: dict[str, int] = defaultdict(int)
    outcomes: dict[str, int] = defaultdict(int)
    for run in runs:
        statuses[run.status] += 1
        outcomes[str((run.outcome or {}).get("kind", "none"))] += 1
    step_rows = (
        await session.execute(
            select(RunStepRow.step, func.avg(RunStepRow.duration_ms), func.avg(RunStepRow.cost_usd), func.count())
            .join(RunRow, RunRow.run_id == RunStepRow.run_id)
            .where(RunRow.replayed.is_(False), RunStepRow.status == "done")
            .group_by(RunStepRow.step)
        )
    ).all()
    retries = await session.scalar(select(func.count()).select_from(LlmCallRow).where(LlmCallRow.attempt > 1))
    capped = await session.scalar(select(func.count()).select_from(LlmCallRow).where(LlmCallRow.outcome == "capped"))
    return {
        "spend": {
            "total_usd": round(spent, 4),
            "cap_usd": max_spend_usd,
            "left_usd": round(max_spend_usd - spent, 4),
            "by_purpose": await spend_by_purpose(session),
        },
        "runs": {"total": len(runs), "by_status": dict(statuses), "by_outcome": dict(outcomes)},
        "tokens": {
            "input": sum(r.input_tokens for r in runs),
            "output": sum(r.output_tokens for r in runs),
            "cache_read": sum(r.cache_read_tokens for r in runs),
            "cache_write": sum(r.cache_write_tokens for r in runs),
        },
        "by_step": {
            step: {
                "avg_seconds": round(float(ms or 0) / 1000, 2),
                "avg_cost_usd": round(float(cost or 0), 5),
                "count": n,
            }
            for step, ms, cost, n in step_rows
        },
        "retries": int(retries or 0),
        "failed_runs": statuses.get("failed", 0) + statuses.get("assistant_unavailable", 0),
        "limits_reached": int(capped or 0),
        "note": "Only live runs count. A replayed run is left out of every average.",
    }


async def interactive_outcomes(session: AsyncSession) -> dict[str, int]:
    """How interactive runs ended: fixed by guided steps or by the approved fix, handed to L1 by reason, and what
    L1 did afterwards."""
    from agent_suite.db.models import AutomationRunRow, HandoffRow, TicketEventRow

    runs = await live_runs(session, None, "interactive")
    fixed_runs = set(
        await session.scalars(select(AutomationRunRow.run_id).where(AutomationRunRow.status == "succeeded"))
    )
    counts: dict[str, int] = defaultdict(int)
    for run in runs:
        kind = str((run.outcome or {}).get("kind", ""))
        if kind == "works_now_in_session":
            counts["fixed by the approved fix" if run.run_id in fixed_runs else "fixed by guided steps"] += 1
        elif kind:
            counts[f"handed to L1: {kind.replace('_', ' ')}"] += 1
        elif run.status in {"assistant_unavailable", "failed"}:
            counts["handed to L1: assistant unavailable"] += 1
    tickets = [r.ticket_id for r in runs]
    events = (
        await session.execute(
            select(TicketEventRow.kind, TicketEventRow.note).where(
                TicketEventRow.ticket_id.in_(tickets), TicketEventRow.actor == "L1 Agent"
            )
        )
    ).all()
    for kind, note in events:
        if kind == "closure":
            counts["confirmed or resolved by L1"] += 1
        elif kind == "escalation":
            counts["escalated to L2"] += 1
        elif "reopen" in (note or "").lower():
            counts["reopened by L1"] += 1
    changed = await session.scalar(
        select(func.count())
        .select_from(HandoffRow)
        .where(HandoffRow.ticket_id.in_(tickets), HandoffRow.changed_by_l1.is_(True))
    )
    counts["handoff changed by L1"] = int(changed or 0)
    return dict(counts)
