"""The handoff for L2: code fills the SOP's four mandatory fields from the ticket record and
marks the handoff complete or lists what is missing. The writer adds only the summary and the recommendation."""

from __future__ import annotations

from agent_suite.domain.models import FactState, Handoff, HandoffText, LookupContext, TicketRecord

FIELD_LABELS = {
    "asset_id": "the asset id",
    "error_text": "the exact error code or message",
    "steps_tried": "the steps tried with their outcomes",
    "store_impact": "the store impact",
}


def _answered(fact: FactState | None) -> bool:
    return fact is not None and fact.status != "unknown"


def build_handoff(record: TicketRecord, lookups: LookupContext | None, text: HandoffText | None = None) -> Handoff:
    form = record.form
    device = lookups.device if lookups else None
    asset_id = device.asset_id if device else ""
    error_text = steps_note = impact = ""
    steps: list[str] = []
    if form is not None:
        if form.error.status == "known":
            error_text = "; ".join(form.error_texts)
        elif form.error.status == "none":
            error_text = "No error code or message is shown."
        elif form.error.status == "not_sure":
            error_text = "Not sure (the store was asked and could not say)."
        if form.steps_tried.status == "none":
            steps_note = "Nothing was tried before the ticket was raised."
        elif form.steps_tried.status == "not_sure":
            steps_note = "Not sure (the store was asked and could not say)."
        steps = list(form.steps_already_tried) or ([steps_note] if steps_note else [])
        impact = form.store_impact if _answered(form.impact) else ""
    filled = {
        "asset_id": bool(asset_id),
        "error_text": bool(error_text),
        "steps_tried": bool(steps),
        "store_impact": bool(impact),
    }
    missing = [FIELD_LABELS[name] for name, ok in filled.items() if not ok]
    return Handoff(
        asset_id=asset_id,
        error_text=error_text,
        steps_tried=steps,
        store_impact=impact,
        summary=text.summary if text else "",
        recommendation=text.recommendation if text else "",
        complete=not missing,
        missing_fields=missing,
    )
