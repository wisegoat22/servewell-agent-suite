"""Masking of contact details, and the rule for which ticket fields a model may see."""

from __future__ import annotations

import re

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Phone numbers: +91-98765-43210, 98765 43210, (022) 2345 6789, +1 555 123 4567 and similar.
_PHONE = re.compile(
    r"(?<![\w-])(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,5}\)[\s.-]?)?"
    r"\d{3,5}[\s.-]?\d{3,5}(?:[\s.-]?\d{2,4})?(?![\w-])"
)
_DIGITS = re.compile(r"\d")

PHONE_MASK = "[phone hidden]"
EMAIL_MASK = "[email hidden]"

# Fields of the ticket being run that a model may see.
MODEL_VISIBLE_TICKET_FIELDS: tuple[str, ...] = (
    "ticket_id",
    "store_id",
    "store_name",
    "date_opened",
    "priority",
    "category",
    "subcategory",
    "subject",
    "description",
    "asset_id",
    "system_version",
    "tags",
    "related_tickets",
)
# Never shown to a model: private contact fields, and fields that can give the answer away.
PRIVATE_TICKET_FIELDS: tuple[str, ...] = ("submitted_by", "contact_phone")
ANSWER_LEAK_FIELDS: tuple[str, ...] = ("escalation_flag", "resolution_notes", "status")


def _mask_phone(match: re.Match[str]) -> str:
    text = match.group(0)
    # Only treat it as a phone number when it has enough digits. Asset ids and versions stay.
    if len(_DIGITS.findall(text)) >= 8:
        return PHONE_MASK
    return text


def mask_contacts(text: str) -> str:
    """Replace email addresses and phone numbers with a fixed mark."""
    masked = _EMAIL.sub(EMAIL_MASK, text)
    return _PHONE.sub(_mask_phone, masked)


def contains_contacts(text: str) -> bool:
    return mask_contacts(text) != text
