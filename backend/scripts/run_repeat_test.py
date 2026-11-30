"""The repeat test. The models take no temperature setting, so the same ticket can get a
different answer. Five development tickets run three times each in one-pass mode; the scorecard run counts as
the first. The report says per ticket whether the routing, the escalation, the first move and the primary
runbook were the same all three times.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from agent_suite.config import get_settings
from agent_suite.core.clock import SystemClock
from agent_suite.core.step_config import get_step_config
from agent_suite.db.models import ScorecardRunRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.engine.events import EventBus
from agent_suite.engine.runner import WorkflowRunner, open_checkpointer
from agent_suite.evaluation.dataset import load_labels
from agent_suite.evaluation.report import write_results
from agent_suite.evaluation.scorecard import ticket_result
from agent_suite.services.llm_gateway import LlmGateway
from agent_suite.services.platform.local import LocalPlatform

TICKETS = ["INC-00316", "INC-00162", "INC-00068", "INC-00114", "INC-00288"]
FIELDS = ("routing", "should_escalate", "proposed_move", "primary_runbook")


async def scorecard_rows() -> dict[str, dict[str, Any]]:
    async with get_sessionmaker()() as session:
        rows = list(
            await session.scalars(
                select(ScorecardRunRow)
                .where(ScorecardRunRow.kind == "scorecard", ScorecardRunRow.name.like("dev set%"))
                .order_by(ScorecardRunRow.started_at)
            )
        )
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        for item in row.metrics.get("rows", []):
            if item.get("status") == "completed":
                found[item["ticket_id"]] = item
    return found


async def main(tickets: list[str]) -> int:
    settings = get_settings()
    sessionmaker = get_sessionmaker()
    labels = load_labels(settings.pack_dir)
    first = await scorecard_rows()
    config = get_step_config()
    clock = SystemClock()
    async with open_checkpointer(settings.database_url) as checkpointer:
        runner = WorkflowRunner(
            checkpointer=checkpointer,
            platform=LocalPlatform(sessionmaker, settings.kb_dirs),
            gateway=LlmGateway(settings=settings, config=config, sessionmaker=sessionmaker, clock=clock),
            sessionmaker=sessionmaker,
            clock=clock,
            bus=EventBus(),
            config=config,
            settings=settings,
        )
        report = []
        for ticket_id in tickets:
            runs = [first[ticket_id]] if ticket_id in first else []
            while len(runs) < 3:
                runs.append(await ticket_result(runner, ticket_id, labels.get(ticket_id), hide_history=True))
            same = {field: len({json.dumps(r.get(field)) for r in runs}) == 1 for field in FIELDS}
            report.append(
                {
                    "ticket_id": ticket_id,
                    "same": same,
                    "runs": [{f: r.get(f) for f in FIELDS} for r in runs],
                    "run_ids": [r["run_id"] for r in runs],
                }
            )
            print(ticket_id, same, flush=True)
    summary = {field: sum(1 for r in report if r["same"][field]) for field in FIELDS} | {"tickets": len(report)}
    async with sessionmaker() as session:
        session.add(
            ScorecardRunRow(
                kind="repeat_test",
                name=f"Repeat test, {len(report)} tickets three times",
                settings={"tickets": tickets},
                metrics={"summary": summary, "rows": report},
                status="completed",
                finished_at=datetime.now(UTC),
            )
        )
        await session.commit()
    print(json.dumps(summary, indent=2))
    print(f"Wrote {await write_results()}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tickets", nargs="*", default=TICKETS)
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.tickets)))
