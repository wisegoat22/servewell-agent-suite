"""Check's code checks on the drafts, run before the judge call.

1. A quoted line in a text must be found in the runbook, the ticket or the store's answers.
2. A code-like token, such as an error code, must come from the ticket, the answers or the knowledge read.
3. An asset id must be the ticket's, one of the store's devices, or one the ticket itself names.
4. The handoff has the SOP's four mandatory fields; a missing field is a warning that L1 sees.
"""

from __future__ import annotations

import re

from agent_suite.domain.models import Handoff, Issue
from agent_suite.services.platform.knowledge import code_tokens
from agent_suite.services.platform.markdown import normalise

# Quote marks are paired in order, the short quotes too, so the text between two quotes is never read as a quote. A
# quote stays inside its paragraph, so one stray mark, as in 3" paper, cannot shift the pairs after it.
_QUOTE = re.compile(r"[\"“]((?:(?!\n\s*\n)[^\"“”])*)[\"”]")
# Only quotes of this length are looked up; a shorter one is a word or a label, such as "printed".
QUOTE_CHARS = range(12, 301)
# Asset ids always have three parts (PRN-0048-P1, RTR-0001-01); store ids (SW-0048) and ticket ids do not.
_ASSET = re.compile(r"\b[A-Z]{2,4}-\d{4}-[A-Z]?\d{1,2}\b")
MIN_QUOTE_WORDS = 3
# A quote is checked sentence by sentence, because a text may quote two sentences that sit in different sources,
# such as a ticket's subject ("Printer not working") and its description ("Please help").
_SENTENCES = re.compile(r"(?<=[.!?;])\s+")


def asset_ids_in(text: str) -> set[str]:
    return set(_ASSET.findall(text))


def quote_found(quote: str, source_text: str) -> bool:
    parts = [normalise(part).rstrip(".,;:!? ") for part in _SENTENCES.split(quote)]
    return all(part in source_text for part in parts if part)


def check_texts(texts: dict[str, str], *, sources: list[str], known_assets: set[str]) -> list[Issue]:
    source_text = normalise(" ".join(sources))
    issues: list[Issue] = []
    for where, text in texts.items():
        if not text:
            continue
        for quote in _QUOTE.findall(text):
            long_enough = len(quote) in QUOTE_CHARS and len(quote.split()) >= MIN_QUOTE_WORDS
            if long_enough and not quote_found(quote, source_text):
                issues.append(
                    Issue(severity="blocker", where=where, problem=f'The quote "{quote}" is not in the sources.')
                )
        for token in code_tokens(text):
            if normalise(token) not in source_text:
                issues.append(
                    Issue(severity="blocker", where=where, problem=f"The code '{token}' appears in no source.")
                )
        for asset_id in sorted(asset_ids_in(text) - known_assets):
            issues.append(
                Issue(severity="blocker", where=where, problem=f"The asset id {asset_id} is not known for this ticket.")
            )
    return issues


def check_handoff(handoff: Handoff | None) -> list[Issue]:
    if handoff is None or handoff.complete:
        return []
    return [
        Issue(
            severity="warning",
            where="handoff",
            problem="The handoff misses " + ", ".join(handoff.missing_fields) + ". L1 collects it before escalating.",
        )
    ]
