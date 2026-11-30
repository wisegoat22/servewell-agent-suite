"""Schemas for raising tickets and starting runs."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class TicketCreate(BaseModel):
    """A ticket from the store form, a ticket JSON in the pack's format, or a title and description."""

    store_id: str = ""
    subject: str = Field(default="", max_length=300)
    description: str = Field(default="", max_length=20000)
    asset_id: str = ""
    submitted_by: str = Field(default="", max_length=200)
    contact_phone: str = Field(default="", max_length=40)
    ticket_json: dict[str, Any] | None = None


class TicketCreated(BaseModel):
    ticket_id: str


class SampleTicket(BaseModel):
    """A sample ticket of the data pack, with the fields the store form shows, so picking one fills the form."""

    ticket_id: str
    store_id: str
    subject: str
    category: str
    subcategory: str
    kind: str
    description: str = ""
    asset_id: str = ""
    submitted_by: str = ""
    contact_phone: str = ""


class RunStart(BaseModel):
    mode: Literal["interactive", "one_pass"] = "interactive"
    hide_history: bool = True


class RunStarted(BaseModel):
    run_id: str
    ticket_id: str
