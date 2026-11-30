"""The scorecard: run a set of tickets in one-pass mode and measure the results against the
answer key, beside the free baselines.

Runs use one-pass mode with ticket history hidden unless told otherwise, two at a time. A ticket whose run
fails is reported as failed, apart from the wrong answers, and never counted as right. Three failed tickets in
a row stop the scorecard, so an outage is not scored as wrong answers; it can be continued later.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from agent_suite.db.models import RunRow, ScorecardRunRow, ToolCallRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.models import RunMode, Ticket
from agent_suite.engine.runner import WorkflowRunner
from agent_suite.evaluation.baselines import baselines
from agent_suite.evaluation.dataset import Label
from agent_suite.evaluation.mapping import first_action
from agent_suite.evaluation.stats import describe, share

FAILED_IN_A_ROW_LIMIT = 3
CONCURRENCY = 2
EXPECTED_ACTION = {"retrieve_runbook_and_guide": "guide", "escalate_l2": "hand_over"}


async def docs_read(run_id: str) -> list[str]:
    async with get_sessionmaker()() as session:
        rows = await session.scalars(
            select(ToolCallRow.arguments).where(
                ToolCallRow.run_id == run_id, ToolCallRow.step == "diagnose", ToolCallRow.tool == "get_document"
            )
        )
        return sorted({str(args.get("doc_id", "")) for args in rows if args})


async def ticket_result(
    runner: WorkflowRunner, ticket_id: str, label: Label | None, hide_history: bool
) -> dict[str, Any]:
    run_id = await runner.create_run(ticket_id, RunMode.ONE_PASS, hide_history=hide_history, purpose="scorecard")
    await runner.run_to_end(
        run_id, runner.initial_state(run_id, ticket_id, RunMode.ONE_PASS, hide_history, "scorecard")
    )
    state = await runner.state(run_id)
    async with get_sessionmaker()() as session:
        run = await session.get(RunRow, run_id)
    assert run is not None
    failed = run.status != "completed" or state is None or state.decision is None
    row: dict[str, Any] = {
        "ticket_id": ticket_id,
        "run_id": run_id,
        "status": "failed" if failed else "completed",
        "error": state.errors[-1].message[:200] if state and state.errors else "",
        "cost_usd": round(run.total_cost_usd, 5),
        "agent_seconds": round(run.agent_working_ms / 1000, 1),
        "first_reply_seconds": round(run.first_reply_working_ms / 1000, 1) if run.first_reply_working_ms else None,
        "first_question_seconds": round(run.first_question_working_ms / 1000, 1)
        if run.first_question_working_ms
        else None,
        "tokens": {
            "input": run.input_tokens,
            "output": run.output_tokens,
            "cache_read": run.cache_read_tokens,
            "cache_write": run.cache_write_tokens,
        },
    }
    if label is not None:
        row["label"] = {
            "routing": label.correct_routing,
            "should_escalate": label.should_escalate,
            "action": EXPECTED_ACTION.get(label.expected_agent_action, label.expected_agent_action),
            "relevant_docs": label.relevant_kb_docs,
        }
    if failed or state is None or state.decision is None:
        return row
    decision, diagnosis = state.decision, state.diagnosis
    read = await docs_read(run_id)
    row.update(
        {
            "routing": decision.scored_routing_label,
            "routing_after_rules": decision.routing_label,
            "should_escalate": decision.should_escalate,
            "proposed_move": decision.proposed_move.value,
            "final_move": decision.final_move.value,
            "action": first_action(decision.final_move.value),
            "rules_applied": decision.rules_applied,
            "primary_runbook": diagnosis.primary_runbook if diagnosis else "",
            "docs_read": read,
            "plan_refs": [state.plan_check.refs_grounded, state.plan_check.refs_checked] if state.plan_check else None,
            "plan_first_valid": state.plan_check.first_attempt_valid if state.plan_check else None,
            "handoff_complete": state.handoff.complete if state.handoff else None,
            "would_ask": [q.text for r in state.record.rounds if r.mode == "would_ask" for q in r.questions],
            "complete_from_ticket": state.record.completed_how == "from_ticket",
            "check_state": state.drafts.check_state,
            "check_attempts": state.check_attempts,
            "first_check_issues": [i.model_dump() for i in state.drafts.check_issues],
            "outcome": state.outcome.kind if state.outcome else "",
        }
    )
    if label is not None:
        row["routing_right"] = row["routing"] == label.correct_routing
        row["action_right"] = row["action"] == row["label"]["action"]
        row["runbook_right"] = row["primary_runbook"] in label.relevant_kb_docs
        loaded = set(read) | {row["primary_runbook"]}
        row["relevant_loaded"] = [len(loaded & set(label.relevant_kb_docs)), len(label.relevant_kb_docs)]
    return row


def measures(rows: list[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in rows if r["status"] == "completed"]
    labelled = [r for r in done if "label" in r]
    tp = sum(1 for r in labelled if r["should_escalate"] and r["label"]["should_escalate"])
    fp = sum(1 for r in labelled if r["should_escalate"] and not r["label"]["should_escalate"])
    fn = sum(1 for r in labelled if not r["should_escalate"] and r["label"]["should_escalate"])
    plans = [r for r in done if r.get("plan_refs")]
    handoffs = [r for r in done if r.get("handoff_complete") is not None]
    grounded = sum(r["plan_refs"][0] for r in plans)
    checked = sum(r["plan_refs"][1] for r in plans)
    return {
        "tickets": len(rows),
        "completed": len(done),
        "failed": [r["ticket_id"] for r in rows if r["status"] == "failed"],
        "routing": share(sum(1 for r in labelled if r["routing_right"]), len(labelled)),
        "escalation_precision": share(tp, tp + fp),
        "escalation_recall": share(tp, tp + fn),
        "action": share(sum(1 for r in labelled if r["action_right"]), len(labelled)),
        "runbook_primary_relevant": share(sum(1 for r in labelled if r["runbook_right"]), len(labelled)),
        "relevant_docs_loaded": f"{sum(r['relevant_loaded'][0] for r in labelled)} of "
        f"{sum(r['relevant_loaded'][1] for r in labelled)}",
        "grounding": share(grounded, checked),
        "plan_valid_first_attempt": share(sum(1 for r in plans if r["plan_first_valid"]), len(plans)),
        "handoff_complete": share(sum(1 for r in handoffs if r["handoff_complete"]), len(handoffs)),
        "complete_from_ticket": share(sum(1 for r in done if r["complete_from_ticket"]), len(done)),
        "would_ask_per_ticket": describe([float(len(r["would_ask"])) for r in done]),
        "check_passed_at_once": share(
            sum(1 for r in done if r["check_state"] == "passed" and r["check_attempts"] == 1), len(done)
        ),
        "first_reply_seconds": describe(
            [r["first_reply_seconds"] for r in done if r["first_reply_seconds"] is not None]
        ),
        "first_question_seconds": describe(
            [r["first_question_seconds"] for r in done if r["first_question_seconds"] is not None]
        ),
        "agent_seconds": describe([r["agent_seconds"] for r in done]),
        "cost_usd": describe([r["cost_usd"] for r in rows]),
        "tokens": {
            k: describe([float(r["tokens"][k]) for r in rows]) for k in ("input", "output", "cache_read", "cache_write")
        },
    }


async def save(row: ScorecardRunRow) -> None:
    async with get_sessionmaker()() as session:
        await session.merge(row)
        await session.commit()


async def run_scorecard(
    runner: WorkflowRunner,
    *,
    name: str,
    kind: str,
    ticket_ids: list[str],
    tickets: dict[str, Ticket],
    labels: dict[str, Label],
    hide_history: bool = True,
    resume_id: int | None = None,
    extra: Callable[[list[dict[str, Any]]], dict[str, Any]] | None = None,
) -> ScorecardRunRow:
    async with get_sessionmaker()() as session:
        row = await session.get(ScorecardRunRow, resume_id) if resume_id else None
    if row is None:
        row = ScorecardRunRow(
            kind=kind,
            name=name,
            settings={
                "tickets": ticket_ids,
                "hide_history": hide_history,
                "mode": "one_pass",
                "version_stamp": await runner.version_stamp(),
            },
            metrics={"rows": []},
            status="running",
        )
        async with get_sessionmaker()() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
    rows: list[dict[str, Any]] = list(row.metrics.get("rows", []))
    done = {r["ticket_id"] for r in rows}
    todo = [t for t in ticket_ids if t not in done]
    lock = asyncio.Lock()
    semaphore = asyncio.Semaphore(CONCURRENCY)
    failed_in_a_row = 0
    stop = asyncio.Event()

    async def one(ticket_id: str) -> None:
        nonlocal failed_in_a_row
        async with semaphore:
            if stop.is_set():
                return
            result = await ticket_result(runner, ticket_id, labels.get(ticket_id), hide_history)
        async with lock:
            rows.append(result)
            failed_in_a_row = failed_in_a_row + 1 if result["status"] == "failed" else 0
            if failed_in_a_row >= FAILED_IN_A_ROW_LIMIT:
                stop.set()
            row.metrics = {"rows": rows}
            await save(row)
            print(
                f"{ticket_id} {result['status']:9} ${result['cost_usd']:.3f} {result.get('routing', '-')} "
                f"(key {result.get('label', {}).get('routing', '-')}) esc={result.get('should_escalate')} "
                f"runbook={result.get('primary_runbook', '')} {result['error'][:80]}",
                flush=True,
            )

    await asyncio.gather(*(one(t) for t in todo))
    ordered = sorted(rows, key=lambda r: ticket_ids.index(r["ticket_id"]) if r["ticket_id"] in ticket_ids else 0)
    summary = measures(ordered)
    summary["baselines"] = baselines([tickets[t] for t in ticket_ids if t in tickets], labels)
    if extra is not None:
        summary.update(extra(ordered))
    row.metrics = {"summary": summary, "rows": ordered}
    row.status = "stopped" if stop.is_set() else "completed"
    row.finished_at = datetime.now(UTC)
    await save(row)
    return row
