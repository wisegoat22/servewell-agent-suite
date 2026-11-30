"""Run every ticket JSON in a folder in one-pass mode.

With --labels in the answer key's format it also reports the scorecard measures. It prints the expected cost
first and refuses to start if that would pass the spending cap. The result is stored like a scorecard run and
shows on the Review page. Each ticket is imported as a new ticket, so the samples are never changed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path

from agent_suite.config import get_settings
from agent_suite.core.clock import SystemClock
from agent_suite.core.step_config import get_step_config
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.models import Ticket, TicketSource
from agent_suite.engine.events import EventBus
from agent_suite.engine.runner import WorkflowRunner, open_checkpointer
from agent_suite.evaluation.dataset import Label
from agent_suite.evaluation.scorecard import run_scorecard
from agent_suite.services.costs import total_spend
from agent_suite.services.llm_gateway import LlmGateway
from agent_suite.services.platform.local import LocalPlatform

EXPECTED_PER_TICKET_USD = 0.40


def read_folder(folder: Path) -> list[tuple[str, Ticket]]:
    """(the ticket id in the file, the ticket to import with a new id)."""
    found = []
    for path in sorted(folder.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        ticket = Ticket.model_validate(raw)
        new_id = f"INC-7{uuid.uuid4().int % 10**6:06d}"
        found.append((ticket.ticket_id, ticket.model_copy(update={"ticket_id": new_id, "source": TicketSource.IMPORT})))
    return found


def read_labels(path: Path, id_map: dict[str, str]) -> dict[str, Label]:
    labels = {}
    for item in json.loads(path.read_text(encoding="utf-8")):
        if item["ticket_id"] in id_map:
            labels[id_map[item["ticket_id"]]] = Label(
                ticket_id=id_map[item["ticket_id"]],
                correct_routing=item["correct_routing"],
                relevant_kb_docs=list(item.get("relevant_kb_docs") or []),
                should_escalate=bool(item.get("should_escalate")),
                expected_agent_action=item.get("expected_agent_action", ""),
                raw=item,
            )
    return labels


async def main(folder: Path, labels_path: Path | None) -> int:
    settings = get_settings()
    sessionmaker = get_sessionmaker()
    items = read_folder(folder)
    async with sessionmaker() as session:
        spent = await total_spend(session)
    expected = len(items) * EXPECTED_PER_TICKET_USD
    print(f"{len(items)} tickets, expected cost about {expected:.2f} dollars.")
    print(f"Spent so far {spent:.2f} of {settings.max_spend_usd:.2f} dollars.")
    if spent + expected > settings.max_spend_usd:
        print("Refused: the expected cost would pass the spending cap.")
        return 2
    platform = LocalPlatform(sessionmaker, settings.kb_dirs)
    for _, ticket in items:
        await platform.create_ticket(ticket)
    id_map = {original: ticket.ticket_id for original, ticket in items}
    labels = read_labels(labels_path, id_map) if labels_path else {}
    config = get_step_config()
    clock = SystemClock()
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
            name=f"Folder run: {folder.name}",
            kind="folder_run",
            ticket_ids=[t.ticket_id for _, t in items],
            tickets={t.ticket_id: t for _, t in items},
            labels=labels,
        )
    summary = {k: v for k, v in row.metrics["summary"].items() if k != "tokens"}
    summary["ticket_ids"] = id_map
    print(json.dumps(summary, indent=2, default=str))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--labels", type=Path, default=None)
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.folder, args.labels)))
