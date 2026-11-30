"""The free baselines shown beside every score. They are simple rules computed from the data,
and two of them use fields that give the answer away, which is why they score well: the ticket history (the L1
note often mentions escalation) and a long description. The agent runs with history hidden."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agent_suite.domain.models import Ticket
from agent_suite.evaluation.dataset import Label
from agent_suite.evaluation.stats import share

LONG_DESCRIPTION_CHARS = 200


def _score(tickets: list[Ticket], labels: dict[str, Label], says_l2: Callable[[Ticket], bool]) -> dict[str, Any]:
    labelled = [t for t in tickets if t.ticket_id in labels]
    right = 0
    tp = fp = fn = 0
    for ticket in labelled:
        label = labels[ticket.ticket_id]
        predicted = says_l2(ticket)
        right += ("l2_escalation" if predicted else "l1_guided") == label.correct_routing
        tp += predicted and label.should_escalate
        fp += predicted and not label.should_escalate
        fn += (not predicted) and label.should_escalate
    return {
        "routing": share(right, len(labelled)),
        "escalation_precision": share(tp, tp + fp),
        "escalation_recall": share(tp, tp + fn),
    }


def baselines(tickets: list[Ticket], labels: dict[str, Label]) -> dict[str, Any]:
    return {
        "always_l2": _score(tickets, labels, lambda t: True),
        "has_history_so_l2": _score(tickets, labels, lambda t: bool(t.ticket_history)),
        "long_description_so_l2": _score(tickets, labels, lambda t: len(t.description) >= LONG_DESCRIPTION_CHARS),
    }
