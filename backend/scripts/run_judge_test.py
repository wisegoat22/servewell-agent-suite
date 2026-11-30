"""The judge test. Builds up to 20 cases from development runs whose plan and texts passed,
each with one planted error, keeps them in tests/fixtures/judge_cases.json, runs them through the plan validator,
Check's code checks and the judge, and reports by kind who caught each error. It also lists every first check
that rejected in the development runs, for reading whether the rejection was right.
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
from agent_suite.db.models import RunStepRow, ScorecardRunRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.engine.graph import build_graph
from agent_suite.engine.runner import open_checkpointer
from agent_suite.engine.state import WorkflowState
from agent_suite.evaluation.judge_test import KINDS, plant, prompt_version, run_case, summarise
from agent_suite.evaluation.report import write_results
from agent_suite.services.llm_gateway import CallBudget, LlmGateway, StepMeter
from agent_suite.services.platform.local import LocalPlatform

# Written to the mounted data folder inside the container; copied to backend/tests/fixtures/judge_cases.json.
FIXTURE_NAME = "judge_cases.json"
CASES = 20


async def dev_runs() -> list[str]:
    async with get_sessionmaker()() as session:
        rows = list(await session.scalars(select(ScorecardRunRow).where(ScorecardRunRow.kind == "scorecard")))
    dev = [r for r in rows if r.name.startswith("dev set")]
    run_ids: list[str] = []
    for row in dev:
        run_ids.extend(r["run_id"] for r in row.metrics.get("rows", []) if r.get("check_state") == "passed")
    return run_ids


async def first_rejections(run_ids: list[str]) -> list[dict[str, Any]]:
    found = []
    async with get_sessionmaker()() as session:
        for run_id in run_ids:
            step = await session.scalar(
                select(RunStepRow)
                .where(RunStepRow.run_id == run_id, RunStepRow.step == "check")
                .order_by(RunStepRow.seq)
                .limit(1)
            )
            if step is not None and "rejected" in step.summary:
                found.append({"run_id": run_id, "issues": step.detail.get("issues", [])})
    return found


async def main(limit: int) -> int:
    settings = get_settings()
    sessionmaker = get_sessionmaker()
    platform = LocalPlatform(sessionmaker, settings.kb_dirs)
    clock = SystemClock()
    gateway = LlmGateway(settings=settings, config=get_step_config(), sessionmaker=sessionmaker, clock=clock)
    run_ids = await dev_runs()
    planted: list[dict[str, Any]] = []
    async with open_checkpointer(settings.database_url) as checkpointer:
        graph = build_graph(checkpointer)
        states: list[WorkflowState] = []
        for run_id in run_ids:
            snapshot = await graph.aget_state({"configurable": {"thread_id": run_id}})
            if snapshot and snapshot.values:
                states.append(WorkflowState.model_validate(snapshot.values))
        rejections = await first_rejections([s.run_id for s in states])
        index = 0
        while len(planted) < limit and index < len(states) * len(KINDS):
            kind = KINDS[index % len(KINDS)]
            state = states[(index // len(KINDS) + index) % len(states)]
            index += 1
            made = plant(state, kind)
            if made is None or any(p["run_id"] == state.run_id and p["kind"] == kind for p in planted):
                continue
            case, description = made
            planted.append(
                {
                    "run_id": state.run_id,
                    "ticket_id": state.ticket_id,
                    "kind": kind,
                    "error": description,
                    "state": case.model_dump(
                        mode="json",
                        include={
                            "run_id",
                            "ticket_id",
                            "ticket",
                            "lookups",
                            "record",
                            "diagnosis",
                            "decision",
                            "drafts",
                            "handoff",
                        },
                    ),
                }
            )
    fixture = settings.data_dir / "runtime" / FIXTURE_NAME
    await asyncio.to_thread(fixture.write_text, json.dumps(planted, indent=1, default=str), encoding="utf-8")
    results = []
    for number, item in enumerate(planted, start=1):
        state = WorkflowState.model_validate({"mode": "one_pass", **item["state"]})
        start = clock.monotonic()
        budget = CallBudget(
            run_id=None,
            purpose="judge_test",
            step_deadline=start + 300,
            stretch_deadline=start + 600,
            meter=StepMeter(),
        )
        result = await run_case(state, platform, gateway, budget, call_no=1000 + number)
        results.append({**{k: v for k, v in item.items() if k != "state"}, "result": result})
        print(f"{item['kind']:20} {item['ticket_id']} -> {result['caught_by']}", flush=True)
    summary = summarise(results)
    summary["first_check_rejections_in_dev"] = rejections
    async with sessionmaker() as session:
        session.add(
            ScorecardRunRow(
                kind="judge_test",
                name=f"Judge test, {len(results)} planted errors",
                settings={
                    "cases": len(results),
                    "fixture": "backend/tests/fixtures/judge_cases.json",
                    "prompt": f"check {prompt_version()}",
                },
                metrics={"summary": summary, "cases": results},
                status="completed",
                finished_at=datetime.now(UTC),
            )
        )
        await session.commit()
    print(json.dumps({k: v for k, v in summary.items() if k != "first_check_rejections_in_dev"}, indent=2))
    print(f"{len(rejections)} first check(s) rejected in the development runs.")
    print(f"Wrote {await write_results()}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=CASES)
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.cases)))
