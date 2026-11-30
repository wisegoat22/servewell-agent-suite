"""Load the data pack and the seeds into Postgres. Safe to run again: reference data is replaced,
sample tickets are upserted, and tickets made in the app are left alone.

The files are parsed as data only. Nothing in them is executed or followed as an instruction.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agent_suite.db.models import (
    AssetRow,
    AutomationPolicyRow,
    DeviceStatusRow,
    KnownIssueRow,
    SlaRow,
    StoreRow,
    TicketEventRow,
    TicketRow,
)
from agent_suite.domain.models import Ticket, TicketSource


@dataclass
class LoadCounts:
    stores: int = 0
    assets: int = 0
    sla_matrix: int = 0
    known_issues: int = 0
    tickets: int = 0
    history_events: int = 0
    policies: int = 0


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _parse_date(value: str) -> date | None:
    value = value.strip()
    return date.fromisoformat(value) if value else None


def _parse_dt(value: str) -> datetime | None:
    value = value.strip()
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def read_pack_tickets(pack_dir: Path) -> list[Ticket]:
    """Read every ticket file in tickets/train. The index file's filename column says raw/, which is wrong."""
    tickets = []
    for path in sorted((pack_dir / "tickets" / "train").glob("INC-*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        tickets.append(Ticket.model_validate({**raw, "source": TicketSource.SAMPLE}))
    return tickets


PLAIN_SAMPLES = "plain_sample_tickets.json"


def read_seed_tickets(seeds_dir: Path) -> list[Ticket]:
    """Sample tickets we wrote ourselves, in plain words as a store manager would type them (tag
    plain_language). They have no answer key, so evaluation never reads them: it reads the data pack's tickets."""
    path = seeds_dir / PLAIN_SAMPLES
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [Ticket.model_validate({**item, "source": TicketSource.SAMPLE}) for item in raw]


def ticket_row_values(ticket: Ticket) -> dict[str, Any]:
    return {
        "ticket_id": ticket.ticket_id,
        "store_id": ticket.store_id,
        "store_name": ticket.store_name,
        "submitted_by": ticket.submitted_by,
        "contact_phone": ticket.contact_phone,
        "date_opened": ticket.date_opened,
        "priority": ticket.priority,
        "category": ticket.category,
        "subcategory": ticket.subcategory,
        "subject": ticket.subject,
        "description": ticket.description,
        "asset_id": ticket.asset_id,
        "system_version": ticket.system_version,
        "tags": ticket.tags,
        "escalation_flag": ticket.escalation_flag,
        "related_tickets": ticket.related_tickets,
        "resolution_notes": ticket.resolution_notes,
        "pack_status": ticket.status,
        "source": ticket.source.value,
        "owner_level": "L1",
        "status": "open",
    }


def _load_reference(session: Session, pack_dir: Path, counts: LoadCounts) -> None:
    stores = _read_csv(pack_dir / "data" / "stores.csv")
    assets = _read_csv(pack_dir / "data" / "assets.csv")
    sla = _read_csv(pack_dir / "data" / "sla_matrix.csv")
    known = _read_csv(pack_dir / "kb" / "system-specs" / "version-matrix.csv")

    for row in stores:
        session.execute(insert(StoreRow).values(**row).on_conflict_do_update(index_elements=["store_id"], set_=row))
    counts.stores = len(stores)

    for row in assets:
        values: dict[str, Any] = {
            **row,
            "install_date": _parse_date(row["install_date"]),
            "last_service_date": _parse_date(row["last_service_date"]),
            "warranty_expiry": _parse_date(row["warranty_expiry"]),
        }
        session.execute(
            insert(AssetRow).values(**values).on_conflict_do_update(index_elements=["asset_id"], set_=values)
        )
    counts.assets = len(assets)

    for row in sla:
        values = {
            "priority": row["priority"],
            "category": row["category"],
            "first_response_minutes": int(row["first_response_minutes"]),
            "resolution_target_minutes": int(row["resolution_target_minutes"]),
            "escalation_to_l2_minutes": int(row["escalation_to_l2_minutes"]),
        }
        session.execute(
            insert(SlaRow).values(**values).on_conflict_do_update(index_elements=["priority", "category"], set_=values)
        )
    counts.sla_matrix = len(sla)

    session.execute(delete(KnownIssueRow))
    session.add_all(KnownIssueRow(**row) for row in known)
    counts.known_issues = len(known)


def _load_tickets(session: Session, pack_dir: Path, counts: LoadCounts, seeds_dir: Path | None = None) -> None:
    tickets = read_pack_tickets(pack_dir) + (read_seed_tickets(seeds_dir) if seeds_dir else [])
    sample_ids = [t.ticket_id for t in tickets]
    session.execute(
        delete(TicketEventRow).where(TicketEventRow.ticket_id.in_(sample_ids), TicketEventRow.kind == "history")
    )
    for ticket in tickets:
        values = ticket_row_values(ticket)
        session.execute(
            insert(TicketRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["ticket_id"], set_={k: v for k, v in values.items() if k != "status"}
            )
        )
        for entry in ticket.ticket_history:
            session.add(
                TicketEventRow(
                    ticket_id=ticket.ticket_id,
                    timestamp=_parse_dt(entry.timestamp) or ticket.date_opened or datetime.now(UTC),
                    actor=entry.actor,
                    kind="history",
                    note=entry.note,
                    data={},
                )
            )
            counts.history_events += 1
    counts.tickets = len(tickets)


def load_policies(session: Session, seeds_dir: Path) -> int:
    policies = json.loads((seeds_dir / "automation_policies.json").read_text(encoding="utf-8"))
    for policy in policies:
        session.execute(
            insert(AutomationPolicyRow)
            .values(**policy)
            .on_conflict_do_update(index_elements=["policy_id"], set_=policy)
        )
    return len(policies)


def reset_demo_device_status(session: Session, seeds_dir: Path, now: datetime | None = None) -> int:
    """Replace the simulated device readings with the seed, valid from now for the seeded number of hours."""
    seeds = json.loads((seeds_dir / "demo_device_status.json").read_text(encoding="utf-8"))
    now = now or datetime.now(UTC)
    session.execute(delete(DeviceStatusRow))
    for seed in seeds:
        session.add(
            DeviceStatusRow(
                asset_id=seed["asset_id"],
                valid_from=now,
                valid_until=now + timedelta(hours=float(seed["valid_for_hours"])),
                observed_at=now,
                printer_detected=bool(seed["printer_detected"]),
                print_service_state=seed["print_service_state"],
                queued_jobs=int(seed["queued_jobs"]),
                last_successful_print_at=now - timedelta(minutes=float(seed["minutes_since_last_good_print"])),
                simulated=True,
            )
        )
    return len(seeds)


def load_all(engine: Engine, pack_dir: Path, seeds_dir: Path) -> LoadCounts:
    counts = LoadCounts()
    with Session(engine) as session, session.begin():
        _load_reference(session, pack_dir, counts)
        _load_tickets(session, pack_dir, counts, seeds_dir)
        counts.policies = load_policies(session, seeds_dir)
        reset_demo_device_status(session, seeds_dir)
    return counts


def table_counts(engine: Engine) -> dict[str, int]:
    with Session(engine) as session:
        return {
            "stores": len(session.scalars(select(StoreRow.store_id)).all()),
            "assets": len(session.scalars(select(AssetRow.asset_id)).all()),
            "sla_matrix": len(session.execute(select(SlaRow.priority)).all()),
            "known_issues": len(session.scalars(select(KnownIssueRow.id)).all()),
            "sample_tickets": len(
                session.scalars(select(TicketRow.ticket_id).where(TicketRow.source == "sample")).all()
            ),
        }
