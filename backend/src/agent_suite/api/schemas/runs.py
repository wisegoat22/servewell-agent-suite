"""Schemas for a run as the screens see it."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

MessageAuthor = Literal["assistant", "l1", "l2"]


class StoreMessage(BaseModel):
    """One message to the store and who sent it. The store page shows the latest, titled by its author."""

    author: MessageAuthor
    text: str


class RunView(BaseModel):
    run_id: str
    ticket_id: str
    status: str
    mode: str
    purpose: str
    llm_mode: str
    replayed: bool
    retry_state: dict[str, Any] = Field(default_factory=dict)
    outcome: dict[str, Any] = Field(default_factory=dict)
    l1_acted: bool = False
    progress: list[str] = Field(default_factory=list)
    store_messages: list[StoreMessage] = Field(default_factory=list)
    case: dict[str, Any] | None = None
    checks: list[dict[str, Any]] = Field(default_factory=list)
    numbers: dict[str, Any] | None = None


class ScreenView(BaseModel):
    run_status: str
    screen: dict[str, Any] | None = None


class Accepted(BaseModel):
    accepted: bool = True
