"""Is the ticket record complete? The test is the four mandatory fields of the escalation SOP (step 3):
the device, the error code or exact message, what was already tried, and the store impact.

A fact counts as answered when its status is known, none or not_sure. Unknown means missing. A device that is
known must also pass the asset check. A device that is not sure, or a problem with no device, counts as
answered, and then no automation may run.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from agent_suite.domain.models import AssetCheck, UnderstandForm

FACT_LABELS = {
    "device": "which device is affected",
    "error": "the error code or exact message",
    "steps_tried": "what was already tried, and what happened",
    "impact": "what the store cannot do because of it",
}


@dataclass
class RecordCheck:
    complete: bool
    missing: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def check_record(form: UnderstandForm | None, device_check: AssetCheck | None) -> RecordCheck:
    if form is None:
        return RecordCheck(False, list(FACT_LABELS), ["The assistant returned no ticket record."])
    missing: list[str] = []
    reasons: list[str] = []
    for fact in ("device", "error", "steps_tried", "impact"):
        if getattr(form, fact).status == "unknown":
            missing.append(fact)
            reasons.append(f"Missing: {FACT_LABELS[fact]}.")
    if form.device.status == "known":
        if not form.device_asset_id:
            missing.append("device")
            reasons.append("The device is marked known but has no asset id.")
        elif device_check is None or not device_check.valid:
            missing.append("device")
            reasons.append(
                f"The device {form.device_asset_id} fails the asset check: "
                f"{device_check.reason if device_check else 'not checked'}"
            )
    unique = list(dict.fromkeys(missing))
    return RecordCheck(complete=not unique, missing=unique, reasons=reasons)
