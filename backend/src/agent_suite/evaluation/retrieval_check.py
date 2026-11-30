"""The free retrieval-only check: for every ticket with an answer key, search with the
subject and description, and report how often a relevant document is the top result and in the top three."""

from __future__ import annotations

from typing import Any

from agent_suite.domain.models import Ticket
from agent_suite.evaluation.dataset import Label, is_pos_offline_ticket, is_printer_ticket
from agent_suite.evaluation.stats import share
from agent_suite.services.platform.client import PlatformClient

CATEGORY_FAMILY = {
    "Printers": "receipt_printer",
    "POS": "pos_terminal",
    "Wi-Fi / Network": "network",
    "Kiosks": "kiosk",
    "Soft Serve": "soft_serve",
    "Online Orders": "online_orders",
}


def family_for(ticket: Ticket) -> str:
    if is_printer_ticket(ticket):
        return "receipt_printer"
    return CATEGORY_FAMILY.get(ticket.category, "")


async def check_ticket(platform: PlatformClient, ticket: Ticket, label: Label, use_family: bool) -> dict[str, Any]:
    query = f"{ticket.subject}\n{ticket.description}"
    family = family_for(ticket) if use_family else ""
    any_docs = await platform.search_knowledge(query, family, [], 5)
    runbooks = await platform.search_knowledge(query, family, ["runbook"], 3)
    relevant = set(label.relevant_kb_docs)
    relevant_runbooks = {d for d in label.relevant_kb_docs if d.startswith("runbooks/")}
    doc_ids = [h.doc_id for h in any_docs.hits]
    runbook_ids = [h.doc_id for h in runbooks.hits]
    return {
        "ticket_id": ticket.ticket_id,
        "printer": is_printer_ticket(ticket),
        "pos_offline": is_pos_offline_ticket(ticket),
        "top": doc_ids[:3],
        "top_runbooks": runbook_ids,
        "relevant": sorted(relevant),
        "top1_relevant": bool(doc_ids) and doc_ids[0] in relevant,
        "top3_relevant": any(d in relevant for d in doc_ids[:3]),
        "has_relevant_runbook": bool(relevant_runbooks),
        "runbook_top1": bool(runbook_ids) and runbook_ids[0] in relevant_runbooks,
        "runbook_top3": any(d in relevant_runbooks for d in runbook_ids[:3]),
        "passes_bar": runbooks.passes_bar,
        "top_similarity": runbooks.hits[0].vector_similarity if runbooks.hits else 0.0,
        "keyword_only": any_docs.keyword_only,
    }


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    with_runbook = [r for r in rows if r["has_relevant_runbook"]]
    return {
        "tickets": len(rows),
        "top1_relevant_any_doc": share(sum(r["top1_relevant"] for r in rows), len(rows)),
        "top3_relevant_any_doc": share(sum(r["top3_relevant"] for r in rows), len(rows)),
        "tickets_with_a_relevant_runbook": len(with_runbook),
        "runbook_top1": share(sum(r["runbook_top1"] for r in with_runbook), len(with_runbook)),
        "runbook_top3": share(sum(r["runbook_top3"] for r in with_runbook), len(with_runbook)),
        "passes_retrieval_bar": share(sum(r["passes_bar"] for r in rows), len(rows)),
    }


async def run_retrieval_check(
    platform: PlatformClient, tickets: dict[str, Ticket], labels: dict[str, Label], use_family: bool
) -> dict[str, Any]:
    rows = [await check_ticket(platform, tickets[t], labels[t], use_family) for t in sorted(labels) if t in tickets]
    return {
        "use_device_family_boost": use_family,
        "keyword_only": any(r["keyword_only"] for r in rows),
        "all_labelled": summarise(rows),
        "printer_set": summarise([r for r in rows if r["printer"]]),
        "pos_offline_set": summarise([r for r in rows if r["pos_offline"]]),
        "rows": rows,
    }
