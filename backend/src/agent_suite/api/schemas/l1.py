"""Schemas for L1's and L2's screens and actions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class L1Action(BaseModel):
    """Every L1 action names the wait it answers; an action for a wait that is no longer current gets a 409."""

    wait_id: str
    note: str = Field(default="", max_length=2000)


class L2Report(L1Action):
    outcome: Literal["fixed", "visit_arranged"]


class ChecklistItem(BaseModel):
    item: str = Field(max_length=300)
    done: bool = True


class HandoffEdit(BaseModel):
    asset_id: str = ""
    error_text: str = ""
    steps_tried: list[str] = Field(default_factory=list)
    store_impact: str = ""
    summary: str = ""
    recommendation: str = ""


class QueueItem(BaseModel):
    ticket_id: str
    store_id: str
    subject: str
    status: str
    priority: str
    run_id: str
    recommendation: str
    urgent: bool
    updated_at: str


class QueueView(BaseModel):
    groups: dict[str, list[QueueItem]]
    assistant: str


class TicketView(BaseModel):
    ticket: dict[str, Any]
    run: dict[str, Any] | None
    case: dict[str, Any] | None
    checks: list[dict[str, Any]]
    handoff: dict[str, Any] | None
    wait: dict[str, Any] | None
    handover: dict[str, Any]
    timeline: list[dict[str, Any]]
    events: list[dict[str, Any]]
    assistant: str
