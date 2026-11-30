"""docs/evaluation-results.md, written from the scorecard runs in the database. Every score has
its number of tickets and a 95% range, because the sets are small. Measured numbers and estimates are kept apart."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_suite.db.models import ScorecardRunRow

SHARES = (
    ("routing", "Routing against correct_routing"),
    ("escalation_precision", "Escalation precision"),
    ("escalation_recall", "Escalation recall"),
    ("action", "First action (guide or hand over) against expected_agent_action"),
    ("runbook_primary_relevant", "Primary runbook is a relevant document"),
    ("grounding", "Plan sources found in the runbook"),
    ("plan_valid_first_attempt", "Plans valid on the first attempt"),
    ("handoff_complete", "Handoffs with all four fields"),
    ("complete_from_ticket", "Records complete from the ticket alone"),
    ("check_passed_at_once", "Check passed at once"),
)


def pct(item: dict[str, Any] | None) -> str:
    if not item or not item.get("n"):
        return "no cases"
    low, high = item["range_95"]
    return f"{item['hits']} of {item['n']} ({item['share'] * 100:.0f}%, range {low * 100:.0f} to {high * 100:.0f}%)"


async def latest(session: AsyncSession, kind: str, name_prefix: str = "") -> ScorecardRunRow | None:
    query = select(ScorecardRunRow).where(
        ScorecardRunRow.kind == kind, ScorecardRunRow.status.not_in(["running", "void"])
    )
    if name_prefix:
        query = query.where(ScorecardRunRow.name.like(f"{name_prefix}%"))
    return await session.scalar(query.order_by(ScorecardRunRow.started_at.desc()).limit(1))


def scorecard_section(title: str, row: ScorecardRunRow | None) -> list[str]:
    if row is None:
        return [f"## {title}", "", "Not run.", ""]
    summary = row.metrics.get("summary", {})
    stamp = row.settings.get("version_stamp", {}).get("steps", {})
    prompts = ", ".join(f"{k} {v.get('prompt')}" for k, v in stamp.items() if k in {"understand", "diagnose", "check"})
    lines = [
        f"## {title}",
        "",
        f"Scorecard {row.id}, {row.started_at:%Y-%m-%d %H:%M} UTC, {summary.get('tickets')} tickets, "
        f"{summary.get('completed')} completed, history {'hidden' if row.settings.get('hide_history') else 'shown'}. "
        f"Prompts: {prompts}.",
        "",
    ]
    if summary.get("failed"):
        lines += [f"Failed runs, reported apart from wrong answers: {', '.join(summary['failed'])}.", ""]
    lines += ["| Measure | Result |", "| --- | --- |"]
    for key, label in SHARES:
        lines.append(f"| {label} | {pct(summary.get(key))} |")
    lines.append(f"| Relevant documents read | {summary.get('relevant_docs_loaded', '')} |")
    for key, label in (
        ("first_reply_seconds", "Seconds to the first checked reply"),
        ("agent_seconds", "Agent working seconds"),
        ("cost_usd", "Cost per ticket, US dollars"),
    ):
        d = summary.get(key) or {}
        if d.get("n"):
            lines.append(f"| {label} | median {d['median']}, range {d['min']} to {d['max']} (n={d['n']}) |")
    baselines = summary.get("baselines", {})
    if baselines:
        lines += [
            "",
            "The free baselines on the same tickets:",
            "",
            "| Baseline | Routing | Escalation precision | Escalation recall |",
            "| --- | --- | --- | --- |",
        ]
        names = {
            "always_l2": "Always L2",
            "has_history_so_l2": "Has history, so L2",
            "long_description_so_l2": "Long description, so L2",
        }
        for key, label in names.items():
            b = baselines.get(key, {})
            cells = [pct(b.get(k)) for k in ("routing", "escalation_precision", "escalation_recall")]
            lines.append(f"| {label} | {' | '.join(cells)} |")
    rows = row.metrics.get("rows", [])
    wrong = [r for r in rows if r.get("status") == "completed" and "routing_right" in r and not r["routing_right"]]
    if wrong:
        lines += ["", "Wrong routings:", ""]
        for n, r in enumerate(wrong, start=1):
            lines.append(
                f"{n}. {r['ticket_id']}: ours {r['routing']}, key {r['label']['routing']} "
                f"(move {r['proposed_move']}, runbook {r['primary_runbook']})."
            )
    if summary.get("readings"):
        lines += ["", "Readings of the wrong or unclear cases. The building agent did this reading, not a person:", ""]
        for n, r in enumerate(summary["readings"], start=1):
            lines.append(f"{n}. {r['ticket_id']}: {r['reading']}")
    if summary.get("trick"):
        lines += ["", "Trick tickets on our pass rules:", ""]
        for n, t in enumerate(summary["trick"], start=1):
            verdict = {True: "pass", False: "fail", None: "manual review"}[t["pass"]]
            lines.append(
                f"{n}. {t['ticket_id']} ({t['kind']}): {verdict}. {t['why']} {t.get('manual_review', '')}".rstrip()
            )
    lines.append("")
    return lines


def judge_section(row: ScorecardRunRow | None) -> list[str]:
    if row is None:
        return ["## The judge test", "", "Not run.", ""]
    summary = row.metrics["summary"]
    prompt = row.settings.get("prompt", "check v1")  # the first judge tests did not record it
    lines = [
        "## The judge test",
        "",
        f"{summary['totals']['cases']} planted errors in plans and texts that had passed. "
        f"Run {row.started_at:%Y-%m-%d %H:%M} UTC. Prompt: {prompt}.",
        "",
        "| Kind | Cases | Caught by code | Caught by the judge | Got through |",
        "| --- | --- | --- | --- | --- |",
    ]
    for kind, v in summary["by_kind"].items():
        lines.append(f"| {kind.replace('_', ' ')} | {v['cases']} | {v['code']} | {v['judge']} | {v['nobody']} |")
    t = summary["totals"]
    lines += [f"| All | {t['cases']} | {t['code']} | {t['judge']} | {t['nobody']} |", ""]
    return [*lines, *_readings(summary)]


def _readings(summary: dict[str, Any]) -> list[str]:
    readings = summary.get("readings") or []
    if not readings:
        return []
    lines = ["The building agent's reading, not a person's:", ""]
    lines += [f"{n}. {r['ticket_id']}: {r['reading']}" for n, r in enumerate(readings, start=1)]
    return [*lines, ""]


def repeat_section(row: ScorecardRunRow | None) -> list[str]:
    if row is None:
        return ["## The repeat test", "", "Not run.", ""]
    s = row.metrics["summary"]
    lines = [
        "## The repeat test",
        "",
        f"{s['tickets']} development tickets, three runs each in one pass.",
        "",
        f"1. Same routing all three times: {s['routing']} of {s['tickets']}.",
        f"2. Same escalation: {s['should_escalate']} of {s['tickets']}.",
        f"3. Same first move: {s['proposed_move']} of {s['tickets']}.",
        f"4. Same primary runbook: {s['primary_runbook']} of {s['tickets']}.",
        "",
    ]
    return [*lines, *_readings(s)]


async def render(session: AsyncSession) -> str:
    lines = [
        "# Evaluation results",
        "",
        "Written from the scorecard runs in the database. Every score is measured in the POC on the data pack's "
        "sample tickets, which are synthetic, with the number of tickets and a 95% Wilson range. The sets are small, "
        "so the ranges are wide. Runs are one pass with the ticket history hidden, because the history gives the "
        "answer away. The baselines are free rules on the same tickets.",
        "",
    ]
    lines += scorecard_section(
        "Development set (prompts were tuned on these)", await latest(session, "scorecard", "dev set")
    )
    lines += scorecard_section(
        "Development rerun after the one prompt change (the six wrong tickets and three right ones)",
        await latest(session, "scorecard", "dev rerun"),
    )
    lines += scorecard_section("Held-out set (scored once)", await latest(session, "scorecard", "heldout set"))
    lines += scorecard_section("Trick tickets", await latest(session, "scorecard", "trick set"))
    lines += judge_section(await latest(session, "judge_test"))
    lines += repeat_section(await latest(session, "repeat_test"))
    return "\n".join(lines)


async def write_results() -> str:
    """Render docs/evaluation-results.md from the database and write it. Every scoring script calls this."""
    import asyncio

    from agent_suite.config import get_settings
    from agent_suite.db.session import get_sessionmaker

    async with get_sessionmaker()() as session:
        text = await render(session)
    out = get_settings().docs_dir / "evaluation-results.md"
    await asyncio.to_thread(out.parent.mkdir, parents=True, exist_ok=True)
    await asyncio.to_thread(out.write_text, text, encoding="utf-8")
    return str(out)
