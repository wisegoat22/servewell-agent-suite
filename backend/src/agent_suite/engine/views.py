"""What a model may see. Only the fields a step needs go into a prompt; the submitter's name and phone never
do, and phone numbers and email addresses in the ticket text are masked first."""

from __future__ import annotations

import json
from typing import Any

from agent_suite.core.security import MODEL_VISIBLE_TICKET_FIELDS, mask_contacts
from agent_suite.domain.models import AssetCheck, GuidedSessionState, LookupContext, Store, Ticket
from agent_suite.engine.priority import base_reason

# What a model needs to know about a store. The region manager's name and the support phone stay out.
MODEL_VISIBLE_STORE_FIELDS = ("store_id", "store_name", "city", "neighborhood", "store_type")


def model_store_view(store: Store | None) -> dict[str, Any] | None:
    return None if store is None else {name: getattr(store, name) for name in MODEL_VISIBLE_STORE_FIELDS}


def model_ticket_view(ticket: Ticket, hide_history: bool, description_limit: int | None = None) -> dict[str, Any]:
    data = ticket.model_dump(mode="json")
    view: dict[str, Any] = {name: data[name] for name in MODEL_VISIBLE_TICKET_FIELDS}
    description = mask_contacts(view["description"])
    if description_limit is not None and len(description) > description_limit:
        description = description[:description_limit] + " [The rest of the description was left out: too long.]"
    view["description"] = description
    view["subject"] = mask_contacts(view["subject"])
    if not hide_history:
        view["ticket_history"] = [{**entry, "note": mask_contacts(entry["note"])} for entry in data["ticket_history"]]
    return view


def ticket_fields_view(ticket: Ticket | None) -> dict[str, Any]:
    """The ticket's own fields without its description, for the judge. The writers see some of these fields, such as
    the category, so the judge must see them too, or a true sentence about them looks unsupported. The description
    stays out: no writer sees it, and the last check before a text goes out reads as little raw text as it can."""
    if ticket is None:
        return {}
    view = model_ticket_view(ticket, hide_history=True)
    del view["description"]
    return view


def effective_asset_check(lookups: LookupContext) -> AssetCheck | None:
    """The asset check that counts: the device the ticket named, or, when it named none, the device the store
    manager confirmed later. A ticket that names its device reads exactly as before."""
    named = lookups.ticket_asset_check
    if (named is None or not named.asset_id) and lookups.device_check is not None:
        return lookups.device_check
    return named


def settled_device_check(lookups: LookupContext | None) -> dict[str, Any]:
    """The asset check of a device settled after the ticket was raised, when it is not the asset the ticket named,
    for example a printer the store manager confirmed on a ticket that named the till. Empty otherwise, so a
    ticket that names its device reads as before."""
    if lookups is None or lookups.device is None or lookups.device_check is None:
        return {}
    if lookups.ticket_asset is not None and lookups.ticket_asset.asset_id == lookups.device.asset_id:
        return {}
    return {"device_check": lookups.device_check.model_dump()}


def lookups_view(lookups: LookupContext) -> dict[str, Any]:
    """The lookups that code ran before any model call, in the shape the agents read."""
    # Until a device is known the earlier tickets are the whole store's, and the name says so.
    earlier = "earlier_tickets_same_device_30_days" if lookups.device else "earlier_tickets_same_store_30_days"
    view: dict[str, Any] = {
        "store": model_store_view(lookups.store),
        "asset_named_in_ticket": lookups.ticket_asset.model_dump() if lookups.ticket_asset else None,
        "asset_check": check.model_dump() if (check := effective_asset_check(lookups)) else None,
        "store_devices": [
            {
                "asset_id": a.asset_id,
                "type": a.asset_type,
                "make": a.make,
                "model": a.model,
                "version": a.system_version,
            }
            for a in lookups.store_assets
        ],
        "category_used_for_sla": lookups.category_used,
        # A device settled after the ticket was raised, for example confirmed by the store manager, when it is not
        # the asset the ticket named. Left out when they are the same, so a ticket that names its device reads as
        # before.
        **(
            {"device_settled_later": {"asset": lookups.device.model_dump(), "check": lookups.device_check.model_dump()}}
            if lookups.device is not None
            and lookups.device_check is not None
            and (lookups.ticket_asset is None or lookups.ticket_asset.asset_id != lookups.device.asset_id)
            else {}
        ),
        "priority": {
            "base": lookups.base_priority,
            "base_from": base_reason(lookups.base_priority_source, lookups.impact_quote),
            "final": lookups.priority,
            "overrides": lookups.priority_overrides,
        },
        "sla": lookups.sla.model_dump() if lookups.sla else None,
        earlier: [
            {
                "ticket_id": t.ticket_id,
                "date_opened": t.date_opened,
                "subject": t.subject,
                "resolution_notes": mask_contacts(t.resolution_notes),
            }
            for t in lookups.related_tickets
        ],
        "known_issues": [k.model_dump() for k in lookups.known_issues],
        "device_status": lookups.device_status.model_dump() if lookups.device_status else None,
        "systems_with_no_record": lookups.unknown_systems,
    }
    if lookups.device and lookups.ticket_asset and lookups.device.asset_id != lookups.ticket_asset.asset_id:
        view["device_settled_on"] = lookups.device.model_dump()
        view["device_check"] = lookups.device_check.model_dump() if lookups.device_check else None
    return view


def session_view(guided: GuidedSessionState, automation: dict[str, Any]) -> dict[str, Any]:
    """The guided session as the closing writers and the judge read it."""
    return {
        "status": guided.status,
        "stop_reason": guided.stop_reason,
        "steps_and_answers": [a.model_dump() for a in guided.answers],
        "automation": {k: v for k, v in automation.items() if k in {"decision", "result", "target_asset_id"}},
    }


def as_block(title: str, payload: Any) -> str:
    return f"<{title}>\n{json.dumps(payload, indent=1, default=str)}\n</{title}>"
