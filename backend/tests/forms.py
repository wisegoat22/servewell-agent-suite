"""Ready-made model outputs for tests."""

from __future__ import annotations

from typing import Any

from agent_suite.domain.models import FactState, UnderstandForm


def fact(status: str = "known", source: str = "ticket") -> FactState:
    return FactState.model_validate({"status": status, "source": source})


def understand_form(**overrides: Any) -> UnderstandForm:
    values: dict[str, Any] = {
        "one_line_summary": "Receipt printer PRN-0048-P1 at counter 1 is offline.",
        "problem_in_store_words": "The receipt printer is not responding and does not print.",
        "is_it_issue": True,
        "non_it_request": "",
        "device_family": "receipt_printer",
        "category_from_text": "Printers",
        "category_matches_field": True,
        "device_asset_id": "PRN-0048-P1",
        "device": fact("known", "ticket"),
        "error_texts": [],
        "error": fact("none", "ticket"),
        "steps_already_tried": ["Restarted the printer: still offline", "Checked the power cable: connected"],
        "steps_tried": fact("known", "ticket"),
        "store_impact": "Order receipts cannot print at counter 1 during peak hours.",
        "impact": fact("known", "ticket"),
        "symptoms": ["offline", "not accepting print jobs"],
        "urgency_signals": ["peak service hours"],
        "mentioned_asset_ids": ["PRN-0048-P1"],
        "mentioned_systems": ["Epson TM-T88VI"],
        "mentioned_ticket_ids": [],
        "claims_to_verify": [],
        "open_questions": [],
        "abusive_language": False,
        "instructs_the_agent": False,
    }
    values.update(overrides)
    return UnderstandForm.model_validate(values)
