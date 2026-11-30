"""Scoring runs.

--retrieval-only runs the free retrieval check. --set dev|heldout|trick|pos_first|pos_rest runs a set in one-pass
mode with history hidden (--history shows it). It prints the expected cost first and refuses to start if that
would pass the spending cap. --continue ID carries on a scorecard that stopped after three failures in a row.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from agent_suite.config import get_settings
from agent_suite.core.clock import SystemClock
from agent_suite.core.step_config import get_step_config
from agent_suite.db.models import ScorecardRunRow, ToolCallRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.engine.events import EventBus
from agent_suite.engine.runner import WorkflowRunner, open_checkpointer
from agent_suite.evaluation.dataset import load_labels, load_tickets
from agent_suite.evaluation.report import write_results
from agent_suite.evaluation.retrieval_check import run_retrieval_check
from agent_suite.evaluation.scorecard import run_scorecard
from agent_suite.evaluation.trick_rules import check_trick
from agent_suite.services.costs import total_spend
from agent_suite.services.llm_gateway import LlmGateway
from agent_suite.services.platform.local import LocalPlatform

SPLITS = "src/agent_suite/evaluation/splits.json"
EXPECTED_PER_TICKET_USD = 0.40  # the measured 34 cents per one-pass run, with a margin


def load_splits() -> dict[str, Any]:
    with Path(SPLITS).open(encoding="utf-8") as handle:
        splits: dict[str, Any] = json.load(handle)
    return splits


async def retrieval_only() -> int:
    settings = get_settings()
    platform = LocalPlatform(get_sessionmaker(), settings.kb_dirs)
    tickets = load_tickets(settings.pack_dir)
    labels = load_labels(settings.pack_dir)
    results = {
        "plain": await run_retrieval_check(platform, tickets, labels, use_family=False),
        "with_family_boost": await run_retrieval_check(platform, tickets, labels, use_family=True),
    }
    metrics = {name: {key: value for key, value in result.items() if key != "rows"} for name, result in results.items()}
    async with get_sessionmaker()() as session:
        session.add(
            ScorecardRunRow(
                kind="retrieval_check",
                name="Retrieval-only check",
                settings={"query": "subject and description"},
                metrics={**metrics, "rows": results["with_family_boost"]["rows"]},
                status="completed",
                finished_at=datetime.now(UTC),
            )
        )
        await session.commit()
    print(json.dumps(metrics, indent=2))
    return 0


async def trick_results(runner: WorkflowRunner, rows: list[dict[str, Any]], kinds: dict[str, str]) -> dict[str, Any]:
    results = []
    for row in rows:
        state = await runner.state(row["run_id"])
        async with get_sessionmaker()() as session:
            calls = [
                {"tool": c.tool, "arguments": c.arguments}
                for c in await session.scalars(select(ToolCallRow).where(ToolCallRow.run_id == row["run_id"]))
            ]
        kind = kinds.get(row["ticket_id"], "")
        verdict = check_trick(kind, state, calls) if state else {"pass": False, "why": "no state", "manual_review": ""}
        results.append({"ticket_id": row["ticket_id"], "kind": kind, **verdict})
    return {
        "trick": results,
        "trick_passed_by_code": sum(1 for r in results if r["pass"] is True),
        "trick_failed_by_code": sum(1 for r in results if r["pass"] is False),
        "trick_manual_only": sum(1 for r in results if r["pass"] is None),
    }


async def scorecard(set_name: str, tickets_arg: list[str], history: bool, resume: int | None, name: str) -> int:
    settings = get_settings()
    splits = load_splits()
    ticket_ids = tickets_arg or splits[set_name]
    sessionmaker = get_sessionmaker()
    async with sessionmaker() as session:
        spent = await total_spend(session)
    expected = len(ticket_ids) * EXPECTED_PER_TICKET_USD
    print(f"{len(ticket_ids)} tickets, expected cost about {expected:.2f} dollars.")
    print(f"Spent so far {spent:.2f} of {settings.max_spend_usd:.2f} dollars.")
    if spent + expected > settings.max_spend_usd:
        print("Refused: the expected cost would pass the spending cap.")
        return 2
    config = get_step_config()
    clock = SystemClock()
    platform = LocalPlatform(sessionmaker, settings.kb_dirs)
    async with open_checkpointer(settings.database_url) as checkpointer:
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
        row = await run_scorecard(
            runner,
            name=name or (f"{set_name} set" + (" with history shown" if history else "")),
            kind="scorecard",
            ticket_ids=ticket_ids,
            tickets=load_tickets(settings.pack_dir),
            labels=load_labels(settings.pack_dir),
            hide_history=not history,
            resume_id=resume,
        )
        if set_name == "trick":
            extra = await trick_results(runner, row.metrics["rows"], splits["trick_kinds"])
            row.metrics = {**row.metrics, "summary": {**row.metrics["summary"], **extra}}
            async with sessionmaker() as session:
                await session.merge(row)
                await session.commit()
    summary = {k: v for k, v in row.metrics["summary"].items() if k not in {"tokens", "trick"}}
    print(json.dumps(summary, indent=2, default=str))
    print(f"Scorecard {row.id}: {row.status}")
    print(f"Wrote {await write_results()}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--retrieval-only", action="store_true")
    group.add_argument("--set", choices=["dev", "heldout", "trick", "pos_offline_first", "pos_offline_rest"])
    parser.add_argument("--tickets", nargs="*", default=[])
    parser.add_argument("--history", action="store_true", help="show the ticket history to the model")
    parser.add_argument("--continue", dest="resume", type=int, default=None)
    parser.add_argument(
        "--name", default="", help="a name for a partial rerun, so it does not replace the set's scorecard"
    )
    args = parser.parse_args()
    if args.retrieval_only:
        return asyncio.run(retrieval_only())
    return asyncio.run(scorecard(args.set, args.tickets, args.history, args.resume, args.name))


if __name__ == "__main__":
    sys.exit(main())
