"""The routing label for scoring.

should_escalate true is l2_escalation. Route out is non_it. Ask is needs_clarification. Everything else is
l1_guided: guide, approved fix, and a handover that stays at L1.
"""

from __future__ import annotations

ROUTING_LABELS = ("l1_guided", "l2_escalation", "needs_clarification", "non_it")


def routing_label(move: str, recommendation: str, should_escalate: bool) -> str:
    if recommendation == "route_out_not_it":
        return "non_it"
    if should_escalate:
        return "l2_escalation"
    if move == "ask":
        return "needs_clarification"
    return "l1_guided"


def first_action(move: str) -> str:
    """The action measure: guide first or hand over first, against expected_agent_action."""
    return "guide" if move in {"guide", "approved_fix"} else "ask" if move == "ask" else "hand_over"
