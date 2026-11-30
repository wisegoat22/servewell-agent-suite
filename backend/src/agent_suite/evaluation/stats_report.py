"""What make stats writes to docs/value-estimate.md and the Stats tab shows: the numbers for one ticket from live
runs (the held-out printer tickets, guided and handovers apart, and the rehearsal runs in the browser), the
outcomes of interactive runs, and the comparison with the manual process."""

from __future__ import annotations

from pathlib import Path
from statistics import mean, median
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_suite.db.models import RunRow, ScorecardRunRow
from agent_suite.evaluation.ticket_stats import NOTE, interactive_outcomes, live_runs, rehearsal_runs, ticket_numbers
from agent_suite.evaluation.value import comparison


async def scorecard_run_ids(session: AsyncSession, name_prefix: str) -> list[str]:
    row = await session.scalar(
        select(ScorecardRunRow)
        .where(ScorecardRunRow.kind == "scorecard", ScorecardRunRow.name.like(f"{name_prefix}%"))
        .order_by(ScorecardRunRow.started_at.desc())
        .limit(1)
    )
    return [r["run_id"] for r in row.metrics.get("rows", [])] if row else []


def _total_tokens(run: RunRow) -> int:
    return run.input_tokens + run.output_tokens + run.cache_read_tokens + run.cache_write_tokens


async def measured_inputs(session: AsyncSession, run_ids: list[str]) -> dict[str, Any]:
    one_pass = [r for r in await live_runs(session, None, "one_pass", run_ids) if r.status == "completed"]
    rehearsal = await rehearsal_runs(session)
    replies = [r.first_reply_working_ms / 1000 for r in one_pass if r.first_reply_working_ms]
    one_pass_cost = mean(r.total_cost_usd for r in one_pass) if one_pass else 0.0
    rehearsal_cost = mean(r.total_cost_usd for r in rehearsal) if rehearsal else 0.0
    return {
        "first_reply_seconds": round(median(replies), 1) if replies else 0.0,
        "model_cost_per_ticket": round(max(one_pass_cost, rehearsal_cost), 4),
        "model_cost_one_pass": round(one_pass_cost, 4),
        "model_cost_rehearsal": round(rehearsal_cost, 4),
        "tokens_per_ticket": round(mean(_total_tokens(r) for r in one_pass), 0) if one_pass else 0.0,
        "runs": len(one_pass),
        "rehearsal_runs": len(rehearsal),
    }


async def stats_bundle(session: AsyncSession, assumptions: Path) -> dict[str, Any]:
    run_ids = await scorecard_run_ids(session, "heldout set")
    source = "the held-out printer tickets"
    if not run_ids:
        run_ids = await scorecard_run_ids(session, "dev set")
        source = "the development printer tickets (the held-out set has not run yet)"
    measured = await measured_inputs(session, run_ids)
    return {
        "source": source,
        "note": NOTE,
        "numbers": await ticket_numbers(session, None, run_ids),
        "outcomes": await interactive_outcomes(session),
        "comparison": comparison(assumptions, measured),
    }


def _d(described: dict[str, Any], digits: int = 1) -> str:
    if not described or described.get("n", 0) == 0:
        return "no runs"
    fmt = f"{{:.{digits}f}}"
    return (
        f"average {fmt.format(described['mean'])}, median {fmt.format(described['median'])}, "
        f"range {fmt.format(described['min'])} to {fmt.format(described['max'])} (n={described['n']})"
    )


def render_markdown(bundle: dict[str, Any]) -> str:
    numbers = bundle["numbers"]
    comp = bundle["comparison"]
    lines = [
        "# The numbers for one ticket, and the comparison with the manual process",
        "",
        "Written by `make stats` from live runs only. A replayed run is left out of every average.",
        "",
        f"{bundle['note']} The numbers below come from {bundle['source']}, run in one pass with history hidden, "
        "and from the rehearsal runs in the browser, which are full interactive runs with a closing pass.",
        "",
        "## One ticket",
        "",
    ]
    for title, summary in (
        ("One pass, guided tickets", numbers["one_pass"]["guided"]),
        ("One pass, handovers", numbers["one_pass"]["handover"]),
        ("In the browser (interactive, with the closing pass)", numbers["interactive"]),
    ):
        lines += [
            f"### {title} ({summary['runs']} runs)",
            "",
            f"1. Seconds to the first checked reply: {_d(summary['first_reply_seconds'])}.",
            f"2. Seconds to the first question: {_d(summary['first_question_seconds'])}.",
            f"3. Agent working seconds: {_d(summary['agent_seconds'])}.",
            f"4. Cost in US dollars: {_d(summary['cost_usd'], 3)}.",
            "5. Tokens: "
            + "; ".join(f"{k.replace('_', ' ')} {_d(summary['tokens'][k], 0)}" for k in summary["tokens"])
            + ".",
            "6. Counts: "
            + "; ".join(f"{k.replace('_', ' ')} {_d(summary['counts'][k])}" for k in summary["counts"])
            + ".",
            "",
        ]
        if summary["by_step"]:
            lines += ["| Step | Seconds | Cost in US dollars |", "| --- | --- | --- |"]
            for step, entry in summary["by_step"].items():
                lines.append(f"| {step} | {_d(entry['seconds'])} | {_d(entry['cost_usd'], 4)} |")
            lines.append("")
    lines += ["## How interactive runs ended", ""]
    lines += [f"{n}. {k}: {v}" for n, (k, v) in enumerate(sorted(bundle["outcomes"].items()), start=1)] or ["None yet."]
    measured = comp["measured"]
    lines += [
        "",
        "## The comparison with the manual process",
        "",
        "Every figure is labelled document, measured or assumption. "
        + (
            "**This comparison is an illustration:** the assumptions are our placeholders, not facts and not the "
            "user's figures."
            if comp["illustration_only"]
            else "The assumptions were confirmed by the user."
        ),
        "",
        f"Measured inputs: {measured['first_reply_seconds']} seconds to the first checked reply (median); model cost "
        f"per ticket {measured['model_cost_per_ticket']} US dollars, the higher of the one-pass average "
        f"({measured['model_cost_one_pass']}) and the rehearsal average ({measured['model_cost_rehearsal']}); "
        f"{measured['tokens_per_ticket']:.0f} tokens per ticket.",
        "",
        "| | Manual today | With the agent |",
        "| --- | --- | --- |",
    ]
    for row in comp["one_ticket"]:
        manual = f"{row['manual']} ({row['manual_label'] or 'not applicable'})"
        lines.append(f"| {row['row']} | {manual} | {row['agent']} ({row['agent_label']}) |")
    lines += [
        "",
        "Per 1,000 tickets, with the formula from the solution design:",
        "",
        "| | Cautious | Middle | High |",
        "| --- | --- | --- | --- |",
    ]
    cases = comp["per_1000"]
    for key, label in (
        ("tickets_through_agent", "Tickets through the agent"),
        ("pilot_type_tickets", "Pilot-type tickets"),
        ("l1_minutes_saved", "L1 minutes saved"),
        ("l2_minutes_saved", "L2 minutes saved"),
        ("downtime_avoided_usd", "Downtime avoided, US dollars"),
        ("running_cost_usd", "Running cost, US dollars"),
        ("value_usd", "Value, US dollars"),
    ):
        cells = [
            "not estimated" if cases[c][key] is None else str(cases[c][key]) for c in ("cautious", "middle", "high")
        ]
        lines.append(f"| {label} | {' | '.join(cells)} |")
    lines += [
        "",
        "The value is without downtime while the share of tickets that stop sales and the revenue per store hour "
        "are not set, and hosting counts as zero while it is not set. A negative value is shown as it comes out: "
        "the model cost is charged on every ticket and the savings are counted for the pilot types only.",
        "",
        "Assumptions in use (placeholders marked):",
        "",
    ]
    for n, item in enumerate(comp["assumptions"].values(), start=1):
        cases_text = ", ".join(
            f"{c} {'not set' if item['cases'][c] is None else item['cases'][c]}" for c in ("cautious", "middle", "high")
        )
        mark = "placeholder" if item["status"] == "placeholder" else "confirmed"
        lines.append(f"{n}. {item['label']}: {cases_text} ({mark}).")
    lines.append("")
    return "\n".join(lines)
