"""The answer keys and the ticket sets used for scoring."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_suite.db.loader import read_pack_tickets
from agent_suite.domain.models import Ticket
from agent_suite.engine.guardrails.scope import is_printer_ticket as _in_printer_scope

POS_OFFLINE_SUBCATEGORIES = ("Terminal Startup", "Screen Frozen", "Network")


@dataclass(frozen=True)
class Label:
    ticket_id: str
    correct_routing: str
    relevant_kb_docs: list[str]
    should_escalate: bool
    expected_agent_action: str
    raw: dict[str, Any]


def load_labels(pack_dir: Path) -> dict[str, Label]:
    raw = json.loads((pack_dir / "labels" / "train_labels.json").read_text(encoding="utf-8"))
    return {
        item["ticket_id"]: Label(
            ticket_id=item["ticket_id"],
            correct_routing=item["correct_routing"],
            relevant_kb_docs=list(item.get("relevant_kb_docs") or []),
            should_escalate=bool(item.get("should_escalate")),
            expected_agent_action=item.get("expected_agent_action", ""),
            raw=item,
        )
        for item in raw
    }


def load_chaos_types(pack_dir: Path) -> dict[str, str]:
    """The trick ticket kind per ticket. Only the index file has it; models never see it."""
    with (pack_dir / "tickets" / "train_index.csv").open(newline="", encoding="utf-8") as handle:
        return {row["ticket_id"]: row["chaos_type"] for row in csv.DictReader(handle) if row["chaos_type"]}


def is_printer_ticket(ticket: Ticket) -> bool:
    return _in_printer_scope(ticket.category, ticket.subcategory)


def is_pos_offline_ticket(ticket: Ticket) -> bool:
    return ticket.category == "POS" and ticket.subcategory in POS_OFFLINE_SUBCATEGORIES


def load_tickets(pack_dir: Path) -> dict[str, Ticket]:
    return {t.ticket_id: t for t in read_pack_tickets(pack_dir)}
