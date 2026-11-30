"""The one shared ticket record that every workflow step reads and writes.

Each part is a Pydantic model from domain/models.py. The Understand agent's messages are stored exactly as
the API returned them, including thinking blocks, and are only ever appended to.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agent_suite.domain.models import (
    CheckResult,
    ChecksSummary,
    Decision,
    Diagnosis,
    Drafts,
    GuidedSessionState,
    Handoff,
    LookupContext,
    Outcome,
    PlanCheckRecord,
    RoundQuestion,
    RunMode,
    SearchResult,
    StepError,
    Ticket,
    TicketRecord,
)


class PendingAsk(BaseModel):
    """A question round waiting for the store manager's answer."""

    tool_use_id: str = ""
    round_no: int = 0
    questions: list[RoundQuestion] = Field(default_factory=list)
    from_step: str = "understand"
    notes: list[str] = Field(default_factory=list)


class WorkflowState(BaseModel):
    run_id: str
    ticket_id: str
    mode: RunMode = RunMode.INTERACTIVE
    hide_history: bool = True
    purpose: str = "demo"

    ticket: Ticket | None = None
    lookups: LookupContext | None = None
    record: TicketRecord = Field(default_factory=TicketRecord)

    # Understand: the agent's conversation and its counters (loop 1).
    understand_messages: list[dict[str, Any]] = Field(default_factory=list)
    understand_turns: int = 0
    understand_read_calls: int = 0
    question_rounds_used: int = 0
    sent_back_once: bool = False
    pending_tool_results: list[dict[str, Any]] = Field(default_factory=list)
    pending_ask: PendingAsk | None = None
    pass_started_at: float = 0.0

    # Diagnose, Decide, Write and Check (loop 2), and the guided session (loop 3).
    search: SearchResult | None = None
    retrieval_passes_bar: bool = False
    unknown_error_codes: list[str] = Field(default_factory=list)
    diagnose_passes: int = 0
    diagnose_tool_calls: int = 0
    diagnose_calls: int = 0
    write_passes: int = 0
    plan_check: PlanCheckRecord | None = None
    check_result: CheckResult | None = None
    diagnosis: Diagnosis | None = None
    proposed_diagnosis: Diagnosis | None = None
    diagnose_feedback: list[str] = Field(default_factory=list)
    decision: Decision | None = None
    drafts: Drafts = Field(default_factory=Drafts)
    plan_attempts: int = 0
    check_attempts: int = 0  # every Check call of the run, also after a question or a change of path
    check_retried: bool = False  # Check rejected this plan or its texts once before it passed them
    closing_rewrites: int = 0
    ask_move_used: bool = False
    guided: GuidedSessionState = Field(default_factory=GuidedSessionState)
    automation: dict[str, Any] = Field(default_factory=dict)

    # The guided session (loop 3), the closing pass and the waits for L1 and L2.
    pending_typed: dict[str, Any] = Field(default_factory=dict)
    closing_kind: str = ""  # works_now or handover: the closing pass runs for these session endings
    closing_done: bool = False
    closing_drafts: Drafts = Field(default_factory=Drafts)
    closing_attempts: int = 0
    handed_over: bool = False
    ticket_stage: str = ""  # waiting_closure, with_l1, escalated, closed or routed_out, as the waits see it
    l1_pending: dict[str, Any] = Field(default_factory=dict)

    handoff: Handoff | None = None
    outcome: Outcome | None = None
    checks: ChecksSummary = Field(default_factory=ChecksSummary)

    # Routing and failures.
    route: str = ""
    screen_seq: int = 0
    failed_step: str = ""
    failed_node: str = ""
    errors: list[StepError] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def state_models() -> list[type]:
    """Every class the checkpointer may rebuild from a saved state."""
    from agent_suite.domain import models

    classes: list[type] = [WorkflowState, PendingAsk]
    for value in vars(models).values():
        if isinstance(value, type) and issubclass(value, BaseModel) and value is not BaseModel:
            classes.append(value)
        if isinstance(value, type) and value.__module__ == models.__name__ and value not in classes:
            classes.append(value)
    return classes
