"""Milestone 4's paid step: run Understand alone on five development tickets with Claude Opus 5.5 and with
Claude Haiku 5.5, in one-pass mode, and report the cost, the time and the differences in the record.

The model for Understand stays Opus afterwards; the user decides from this report.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from agent_suite.config import get_settings
from agent_suite.core.clock import SystemClock
from agent_suite.core.step_config import get_step_config
from agent_suite.db.models import LlmCallRow, QuestionRoundRow, RunRow, ScorecardRunRow, ToolCallRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.models import RunMode
from agent_suite.engine.events import EventBus
from agent_suite.engine.runner import WorkflowRunner, open_checkpointer
from agent_suite.services.llm_gateway import LlmGateway
from agent_suite.services.platform.local import LocalPlatform

TICKETS = ["INC-00316", "INC-00162", "INC-00068", "INC-00114", "INC-00288"]
MODELS = ["claude-opus-5-5", "claude-haiku-5-5"]
COMPARED = ["is_it_issue", "device_family", "category_from_text", "device_asset_id"]


async def run_one(runner: WorkflowRunner, ticket_id: str) -> dict[str, Any]:
    run_id = await runner.create_run(ticket_id, RunMode.ONE_PASS, hide_history=True, purpose="dev")
    await runner.run_to_end(run_id, runner.initial_state(run_id, ticket_id, RunMode.ONE_PASS, True, "dev"))
    state = await runner.state(run_id)
    async with get_sessionmaker()() as session:
        run = await session.get(RunRow, run_id)
        assert run is not None
        calls = await session.scalar(select(func.count()).select_from(LlmCallRow).where(LlmCallRow.run_id == run_id))
        tools = await session.scalar(
            select(func.count())
            .select_from(ToolCallRow)
            .where(ToolCallRow.run_id == run_id, ToolCallRow.step == "understand")
        )
        rounds = list(await session.scalars(select(QuestionRoundRow).where(QuestionRoundRow.run_id == run_id)))
    form = state.record.form if state else None
    return {
        "ticket_id": ticket_id,
        "run_id": run_id,
        "status": run.status,
        "cost_usd": round(run.total_cost_usd, 5),
        "agent_seconds": round(run.agent_working_ms / 1000, 1),
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "cache_read_tokens": run.cache_read_tokens,
        "cache_write_tokens": run.cache_write_tokens,
        "model_calls": int(calls or 0),
        "agent_tool_calls": int(tools or 0),
        "would_ask": [q["fact"] for r in rounds for q in r.questions],
        "complete": bool(state and state.record.complete),
        "missing": state.record.missing_facts if state else [],
        "facts": {f: getattr(form, f).status for f in ("device", "error", "steps_tried", "impact")} if form else {},
        "fields": {f: getattr(form, f) for f in COMPARED} if form else {},
        "summary": form.one_line_summary if form else "",
        "error": state.errors[-1].message if state and state.errors else "",
    }


async def main(tickets: list[str], models: list[str], save: bool) -> int:
    settings = get_settings()
    sessionmaker = get_sessionmaker()
    platform = LocalPlatform(sessionmaker, settings.kb_dirs)
    results: dict[str, list[dict[str, Any]]] = {}
    async with open_checkpointer(settings.database_url) as checkpointer:
        for model in models:
            config = get_step_config().model_copy(deep=True)
            config.steps["understand"].model = model
            clock = SystemClock()
            gateway = LlmGateway(settings=settings, config=config, sessionmaker=sessionmaker, clock=clock)
            runner = WorkflowRunner(
                checkpointer=checkpointer,
                platform=platform,
                gateway=gateway,
                sessionmaker=sessionmaker,
                clock=clock,
                bus=EventBus(),
                config=config,
                settings=settings,
            )
            results[model] = [await run_one(runner, ticket) for ticket in tickets]

    differences = []
    pairs = zip(results[MODELS[0]], results[MODELS[1]], strict=True) if set(MODELS) <= set(results) else []
    for opus, haiku in pairs:
        diff = {
            key: {"opus": opus["fields"].get(key), "haiku": haiku["fields"].get(key)}
            for key in COMPARED
            if opus["fields"].get(key) != haiku["fields"].get(key)
        }
        diff.update(
            {
                f"fact:{key}": {"opus": opus["facts"].get(key), "haiku": haiku["facts"].get(key)}
                for key in ("device", "error", "steps_tried", "impact")
                if opus["facts"].get(key) != haiku["facts"].get(key)
            }
        )
        if sorted(opus["would_ask"]) != sorted(haiku["would_ask"]):
            diff["would_ask"] = {"opus": opus["would_ask"], "haiku": haiku["would_ask"]}
        differences.append({"ticket_id": opus["ticket_id"], "differences": diff})

    totals = {
        model: {
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
            "mean_cost_usd": round(sum(r["cost_usd"] for r in rows) / len(rows), 4),
            "mean_seconds": round(sum(r["agent_seconds"] for r in rows) / len(rows), 1),
            "complete": sum(r["complete"] for r in rows),
        }
        for model, rows in results.items()
    }
    report = {"tickets": tickets, "totals": totals, "results": results, "differences": differences}
    if not save:
        print(json.dumps(report, indent=2, default=str))
        return 0
    async with sessionmaker() as session:
        session.add(
            ScorecardRunRow(
                kind="understand_comparison",
                name="Understand on Opus 5.5 and Haiku 5.5",
                settings={"tickets": tickets, "models": models, "mode": "one_pass"},
                metrics=report,
                status="completed",
                finished_at=datetime.now(UTC),
            )
        )
        await session.commit()
    out = settings.data_dir / "runtime" / "understand-comparison.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"totals": totals, "differences": differences}, indent=2, default=str))
    for model, rows in results.items():
        for row in rows:
            print(
                f"{model:17} {row['ticket_id']} {row['status']:9} ${row['cost_usd']:.4f} {row['agent_seconds']:5.1f}s "
                f"in={row['input_tokens']} out={row['output_tokens']} calls={row['model_calls']} "
                f"tools={row['agent_tool_calls']} complete={row['complete']} ask={row['would_ask']} {row['error'][:60]}"
            )
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tickets", nargs="*", default=TICKETS)
    parser.add_argument("--models", nargs="*", default=MODELS)
    parser.add_argument("--no-save", action="store_true", help="print the report only (for a smoke test)")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.tickets, args.models, save=not args.no_save)))
