"""Step 1, Receive (code): validate the ticket, apply the description limit and record what was masked."""

from __future__ import annotations

from typing import Any

from agent_suite.core.security import contains_contacts
from agent_suite.domain.exceptions import NotFoundError
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.state import WorkflowState
from agent_suite.services.llm_gateway import StepMeter


@step_node("receive")
async def receive(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    ticket = await deps.platform.get_ticket(state.ticket_id)
    if ticket is None:
        raise NotFoundError(f"Ticket {state.ticket_id} does not exist.")
    notes: list[str] = []
    limit = deps.config.limits.description_chars
    if len(ticket.description) > limit:
        notes.append(f"The description is longer than {limit} characters; the rest is left out for the model.")
    if contains_contacts(ticket.description) or contains_contacts(ticket.subject):
        notes.append("Phone numbers or email addresses in the ticket text were masked before any model saw it.")
    if state.hide_history and ticket.ticket_history:
        notes.append("The ticket's support history is hidden from the model for this run.")
    summary = f"Received {ticket.ticket_id}: {ticket.subject[:90]}"
    return {
        "ticket": ticket,
        "notes": [*state.notes, *notes],
        "pass_started_at": deps.clock.now().timestamp(),
        SUMMARY: summary,
        DETAIL: {"source": ticket.source.value, "mode": state.mode.value, "notes": notes},
    }
