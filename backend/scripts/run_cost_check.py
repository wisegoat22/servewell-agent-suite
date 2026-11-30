"""The paid part of the cost check: run the same five development
tickets through the whole flow in one-pass mode and report the average cost, time and tokens per ticket, whether
every plan passed the validator, and the measured times per step and per call for setting the time limits.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from agent_suite.config import get_settings
from agent_suite.core.clock import SystemClock
from agent_suite.core.step_config import get_step_config
from agent_suite.db.models import LlmCallRow, RunRow, RunStepRow, ScorecardRunRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.models import RunMode
from agent_suite.engine.events import EventBus
from agent_suite.engine.runner import WorkflowRunner, open_checkpointer
from agent_suite.services.llm_gateway import LlmGateway
from agent_suite.services.platform.local import LocalPlatform

TICKETS = ["INC-00316", "INC-00162", "INC-00068", "INC-00114", "INC-00288"]
LIMIT_PER_TICKET_USD = 0.45


async def run_one(runner: WorkflowRunner, ticket_id: str) -> dict[str, Any]:
    run_id = await runner.create_run(ticket_id, RunMode.ONE_PASS, hide_history=True, purpose="dev")
    await runner.run_to_end(run_id, runner.initial_state(run_id, ticket_id, RunMode.ONE_PASS, True, "dev"))
    state = await runner.state(run_id)
    async with get_sessionmaker()() as session:
        run = await session.get(RunRow, run_id)
        assert run is not None
        calls = list(await session.scalars(select(LlmCallRow).where(LlmCallRow.run_id == run_id)))
        steps = list(await session.scalars(select(RunStepRow).where(RunStepRow.run_id == run_id)))
    by_step: dict[str, dict[str, float]] = defaultdict(lambda: {"cost": 0.0, "calls": 0, "max_call_s": 0.0})
    for call in calls:
        entry = by_step[call.step]
        entry["cost"] += call.cost_usd
        entry["calls"] += 1
        entry["max_call_s"] = max(entry["max_call_s"], call.duration_ms / 1000)
    step_seconds: dict[str, float] = defaultdict(float)
    for step in steps:
        step_seconds[step.step] += (step.duration_ms or 0) / 1000
    decision = state.decision if state else None
    diagnosis = state.diagnosis if state else None
    return {
        "ticket_id": ticket_id,
        "run_id": run_id,
        "status": run.status,
        "cost_usd": round(run.total_cost_usd, 5),
        "agent_seconds": round(run.agent_working_ms / 1000, 1),
        "first_reply_seconds": round(run.first_reply_working_ms / 1000, 1) if run.first_reply_working_ms else None,
        "tokens": {
            "input": run.input_tokens,
            "output": run.output_tokens,
            "cache_read": run.cache_read_tokens,
            "cache_write": run.cache_write_tokens,
        },
        "model_calls": len(calls),
        "by_step": {k: {kk: round(vv, 5) for kk, vv in v.items()} for k, v in by_step.items()},
        "step_seconds": {k: round(v, 1) for k, v in step_seconds.items()},
        "proposed_move": decision.proposed_move.value if decision else "",
        "final_move": decision.final_move.value if decision else "",
        "routing_label": decision.routing_label if decision else "",
        "should_escalate": decision.should_escalate if decision else None,
        "primary_runbook": diagnosis.primary_runbook if diagnosis else "",
        "plan_valid": state.plan_check.valid if state and state.plan_check else None,
        "plan_first_attempt_valid": state.plan_check.first_attempt_valid if state and state.plan_check else None,
        "plan_grounded": f"{state.plan_check.refs_grounded}/{state.plan_check.refs_checked}"
        if state and state.plan_check
        else "",
        "plan_problems": state.plan_check.problems if state and state.plan_check else [],
        "check_state": state.drafts.check_state if state else "",
        "check_attempts": state.check_attempts if state else 0,
        "check_issues": [i.model_dump() for i in state.drafts.check_issues] if state else [],
        "diagnose_tool_calls": state.diagnose_tool_calls if state else 0,
        "outcome": state.outcome.model_dump() if state and state.outcome else {},
        "error": state.errors[-1].message if state and state.errors else "",
    }


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    max_call: dict[str, float] = defaultdict(float)
    max_step: dict[str, float] = defaultdict(float)
    for row in rows:
        for step, entry in row["by_step"].items():
            max_call[step] = max(max_call[step], entry["max_call_s"])
        for step, seconds in row["step_seconds"].items():
            max_step[step] = max(max_step[step], seconds)
    mean_cost = sum(r["cost_usd"] for r in rows) / n
    return {
        "tickets": n,
        "total_cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
        "mean_cost_usd": round(mean_cost, 4),
        "max_cost_usd": round(max(r["cost_usd"] for r in rows), 4),
        "inside_limit": mean_cost <= LIMIT_PER_TICKET_USD,
        "mean_agent_seconds": round(sum(r["agent_seconds"] for r in rows) / n, 1),
        "max_agent_seconds": max(r["agent_seconds"] for r in rows),
        "mean_tokens": {k: round(sum(r["tokens"][k] for r in rows) / n) for k in rows[0]["tokens"]},
        "plans_valid": sum(1 for r in rows if r["plan_valid"]),
        "plans_made": sum(1 for r in rows if r["plan_valid"] is not None),
        "checks_passed": sum(1 for r in rows if r["check_state"] == "passed"),
        "completed": sum(1 for r in rows if r["status"] == "completed"),
        "slowest_call_seconds_by_step": {k: round(v, 1) for k, v in sorted(max_call.items())},
        "slowest_step_seconds": {k: round(v, 1) for k, v in sorted(max_step.items())},
    }


async def main(tickets: list[str], save: bool) -> int:
    settings = get_settings()
    sessionmaker = get_sessionmaker()
    platform = LocalPlatform(sessionmaker, settings.kb_dirs)
    config = get_step_config()
    async with open_checkpointer(settings.database_url) as checkpointer:
        clock = SystemClock()
        runner = WorkflowRunner(
            checkpointer=checkpointer,
            platform=platform,
            gateway=LlmGateway(settings=settings, config=config, sessionmaker=sessionmaker, clock=clock),
            sessionmaker=sessionmaker,
            clock=clock,
            bus=EventBus(),
            config=config,
            settings=settings,
        )
        rows = [await run_one(runner, ticket) for ticket in tickets]
    summary = summarise(rows)
    report = {"summary": summary, "results": rows}
    out = settings.data_dir / "runtime" / ("cost-check.json" if save else "cost-check-smoke.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    if save:
        async with sessionmaker() as session:
            session.add(
                ScorecardRunRow(
                    kind="cost_check",
                    name="Cost check: five development tickets, whole flow, one pass",
                    settings={"tickets": tickets, "mode": "one_pass", "config_hash": config.config_hash},
                    metrics=report,
                    status="completed",
                    finished_at=datetime.now(UTC),
                )
            )
            await session.commit()
    print(json.dumps(summary, indent=2))
    for r in rows:
        print(
            f"{r['ticket_id']} {r['status']:9} ${r['cost_usd']:.4f} {r['agent_seconds']:5.1f}s "
            f"calls={r['model_calls']} move={r['proposed_move']}->{r['final_move']} {r['routing_label']} "
            f"esc={r['should_escalate']} runbook={r['primary_runbook']} plan={r['plan_valid']} "
            f"({r['plan_grounded']}) check={r['check_state']}/{r['check_attempts']} {r['error'][:80]}"
        )
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tickets", nargs="*", default=TICKETS)
    parser.add_argument("--no-save", action="store_true", help="a smoke test: no scorecard row")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.tickets, save=not args.no_save)))
