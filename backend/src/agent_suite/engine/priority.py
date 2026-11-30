"""Priority by rules, never by tone (Decide rule 10, from the escalation SOP's override table).

The base priority comes from, in this order: the impact level the store manager picks; the ticket's own priority;
the impact level the ticket's own words show (the Understand agent names the level and copies the words, and code
uses it only when the words are in the ticket); otherwise P3. Then: one level up for peak hours (11:00 to 14:00 or
18:00 to 21:00 local time of date_opened), one up for a corporate store (our reading of the SOP's VIP customer rule),
one up for the same issue reported more than twice in 30 days, and one down for a known issue with an available fix.
Never above P1 or below P4.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from agent_suite.core.security import mask_contacts
from agent_suite.domain.models import KnownIssue
from agent_suite.engine.guardrails.grounding import quote_found
from agent_suite.services.platform.markdown import normalise

LEVELS = ["P1", "P2", "P3", "P4"]
DEFAULT_PRIORITY = "P3"
IMPACT_PRIORITY = {"critical": "P1", "high": "P2", "medium": "P3", "low": "P4"}
# Where the base priority came from.
STORE_ANSWER = "store impact answer"
TICKET_FIELD = "ticket"
TICKET_WORDS = "impact in the ticket's words"
DEFAULT_SOURCE = "default P3"
# The ticket's words for an impact level must be at least this long, so one word such as "down" never sets a level.
IMPACT_QUOTE_WORDS = 3
PEAK_WINDOWS = ((11, 14), (18, 21))
# Peak hours are the store's local time. Every store in the data pack is in an Indian city and every ticket time
# carries +05:30, so local time is India time. The database returns times in UTC, so the opening time is turned
# back into India time before the hour is read. India has no daylight saving, so a fixed offset is exact. In
# production the time zone would come from each store's record.
STORE_TIME = timezone(timedelta(hours=5, minutes=30), "IST")


@dataclass(frozen=True)
class PriorityResult:
    base: str
    final: str
    overrides: list[str]


def impact_from_ticket(level: str, quote: str, subject: str, description: str) -> str:
    """The impact level the ticket's own words show, or "" when the level is unknown or the words are not in the
    ticket. The words are looked for in the text the model saw, with phone numbers and emails hidden."""
    words = quote.strip()
    if level not in IMPACT_PRIORITY or len(words.split()) < IMPACT_QUOTE_WORDS:
        return ""
    return level if quote_found(words, normalise(f"{subject} {mask_contacts(description)}")) else ""


def base_reason(source: str, quote: str) -> str:
    """Where the base priority came from, in words L1 can read."""
    if source == STORE_ANSWER:
        return "the store manager's impact answer"
    if source == TICKET_FIELD:
        return "the ticket's own priority"
    if source == TICKET_WORDS:
        return f'the ticket\'s words "{quote}"'
    return "the default"


def in_peak_hours(opened: datetime | None) -> bool:
    if opened is None:
        return False
    local = opened.astimezone(STORE_TIME) if opened.tzinfo is not None else opened
    hour = local.hour + local.minute / 60
    return any(start <= hour < end for start, end in PEAK_WINDOWS)


def has_known_fix(issues: list[KnownIssue]) -> bool:
    return any(
        issue.known_bugs.strip().lower() not in {"", "none known", "none"}
        and issue.patch_available.lower().startswith("yes")
        for issue in issues
    )


def _shift(level: str, steps: int) -> str:
    index = LEVELS.index(level) if level in LEVELS else LEVELS.index(DEFAULT_PRIORITY)
    return LEVELS[max(0, min(len(LEVELS) - 1, index + steps))]


def apply_priority_rules(
    base: str,
    *,
    opened: datetime | None,
    store_type: str,
    same_issue_earlier_30_days: int,
    known_issues: list[KnownIssue],
) -> PriorityResult:
    base = base if base in LEVELS else DEFAULT_PRIORITY
    level = base
    overrides: list[str] = []
    if in_peak_hours(opened):
        level = _shift(level, -1)
        overrides.append("peak hours: one level up")
    if store_type.lower() == "corporate":
        level = _shift(level, -1)
        overrides.append("corporate store: one level up")
    if same_issue_earlier_30_days >= 2:
        level = _shift(level, -1)
        overrides.append("same issue reported more than twice in 30 days: one level up")
    if has_known_fix(known_issues):
        level = _shift(level, 1)
        overrides.append("known issue with an available fix: one level down")
    return PriorityResult(base=base, final=level, overrides=overrides)
