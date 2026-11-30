"""The comparison with the manual process. Every figure carries one of three labels:
document, measured or assumption. Assumptions come from configs/value_assumptions.yaml with a cautious, a
middle and a high case, each a placeholder or confirmed.

Three rules keep it honest: a settings file where the share the store fixes and the share escalated add up to
more than 1 is refused; while the downtime figures are not set, the value is labelled as without downtime;
and the result is shown as it comes out, even when it is negative.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

CASES = ("cautious", "middle", "high")
DOWNTIME_KEYS = ("stops_sales_share", "revenue_per_store_hour")


class ValueSettingsError(ValueError):
    pass


def load_assumptions(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    for case in CASES:
        fixes = data["assumptions"]["store_fix_share"]["cases"][case] or 0
        escalated = data["assumptions"]["escalated_share"]["cases"][case] or 0
        if fixes + escalated > 1:
            raise ValueSettingsError(
                f"In the {case} case the share the store fixes ({fixes}) and the share escalated ({escalated}) add up "
                "to more than 1."
            )
    return data


def _value(data: dict[str, Any], group: str, key: str, case: str) -> float | None:
    raw = data[group][key]["cases"][case]
    return None if raw is None else float(raw)


def one_case(data: dict[str, Any], case: str, measured: dict[str, float]) -> dict[str, Any]:
    def a(key: str) -> float:
        return _value(data, "assumptions", key, case) or 0.0

    wait = _value(data, "document", "wait_minutes", case) or 0.0
    first_reply_minutes = measured["first_reply_seconds"] / 60
    model_cost = measured["model_cost_per_ticket"]
    through = 1000 * a("agent_share")
    pilot = 1000 * a("pilot_share")
    fixed = pilot * a("store_fix_share")
    l1_saved = fixed * (a("l1_minutes_today") - a("l1_minutes_with_agent")) + (pilot - fixed) * a(
        "l1_minutes_saved_handover"
    )
    l2_saved = pilot * a("escalated_share") * a("l2_minutes_saved_escalation")
    downtime_set = all(_value(data, "assumptions", k, case) is not None for k in DOWNTIME_KEYS)
    downtime = (
        pilot * a("stops_sales_share") * max(0.0, wait - first_reply_minutes) * a("revenue_per_store_hour") / 60
        if downtime_set
        else 0.0
    )
    running = model_cost * through + a("hosting_per_1000")
    value = l1_saved * a("l1_cost_per_hour") / 60 + l2_saved * a("l2_cost_per_hour") / 60 + downtime - running
    return {
        "tickets_through_agent": round(through),
        "pilot_type_tickets": round(pilot),
        "l1_minutes_saved": round(l1_saved, 1),
        "l2_minutes_saved": round(l2_saved, 1),
        "downtime_avoided_usd": round(downtime, 2) if downtime_set else None,
        "running_cost_usd": round(running, 2),
        "hosting_set": _value(data, "assumptions", "hosting_per_1000", case) is not None,
        "value_usd": round(value, 2),
        "without_downtime": not downtime_set,
    }


def one_ticket(data: dict[str, Any], measured: dict[str, float]) -> list[dict[str, Any]]:
    def middle(key: str) -> float | None:
        return _value(data, "assumptions", key, "middle")

    l1_today, l1_with = middle("l1_minutes_today"), middle("l1_minutes_with_agent")
    per_minute = (middle("l1_cost_per_hour") or 0) / 60
    status = data["assumptions"]["l1_minutes_today"]["status"]
    return [
        {
            "row": "Time to a first useful response",
            "manual": "30 to 45 minutes at peak",
            "manual_label": "document",
            "agent": f"{measured['first_reply_seconds']:.0f} seconds to the first checked reply",
            "agent_label": "measured",
        },
        {
            "row": "L1 time on the ticket",
            "manual": f"{l1_today} minutes",
            "manual_label": f"assumption ({status})",
            "agent": f"{l1_with} minutes",
            "agent_label": f"assumption ({status})",
        },
        {
            "row": "Cost of handling the ticket",
            "manual": f"{(l1_today or 0) * per_minute:.2f} US dollars",
            "manual_label": f"assumption ({status})",
            "agent": f"{measured['model_cost_per_ticket'] + (l1_with or 0) * per_minute:.2f} US dollars "
            f"({measured['model_cost_per_ticket']:.2f} model, measured)",
            "agent_label": "measured plus assumption",
        },
        {
            "row": "Tokens",
            "manual": "none",
            "manual_label": "",
            "agent": f"{measured['tokens_per_ticket']:.0f} per ticket",
            "agent_label": "measured",
        },
    ]


def comparison(path: Path, measured: dict[str, float]) -> dict[str, Any]:
    data = load_assumptions(path)
    placeholders = [v["label"] for v in data["assumptions"].values() if v["status"] == "placeholder"]
    return {
        "measured": measured,
        "one_ticket": one_ticket(data, measured),
        "per_1000": {case: one_case(data, case, measured) for case in CASES},
        "assumptions": data["assumptions"],
        "document": data["document"],
        "placeholders": placeholders,
        "illustration_only": bool(placeholders),
    }
