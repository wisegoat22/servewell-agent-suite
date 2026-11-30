"""SQLAlchemy tables. The LangGraph checkpoint tables are created by the checkpointer."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, ClassVar

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIM = 768


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {dict[str, Any]: JSONB, list[Any]: JSONB}


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Reference data, straight copies of the data pack files -------------------------------


class StoreRow(Base):
    __tablename__ = "stores"
    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    store_name: Mapped[str] = mapped_column(Text)
    city: Mapped[str] = mapped_column(Text)
    neighborhood: Mapped[str] = mapped_column(Text)
    store_type: Mapped[str] = mapped_column(String(16))
    region_manager: Mapped[str] = mapped_column(Text)
    support_phone: Mapped[str] = mapped_column(Text)


class AssetRow(Base):
    __tablename__ = "assets"
    asset_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.store_id"), index=True)
    asset_type: Mapped[str] = mapped_column(Text)
    make: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    system_version: Mapped[str] = mapped_column(Text)
    serial_number: Mapped[str] = mapped_column(Text)
    install_date: Mapped[date | None] = mapped_column(Date)
    last_service_date: Mapped[date | None] = mapped_column(Date)
    warranty_expiry: Mapped[date | None] = mapped_column(Date)


class SlaRow(Base):
    __tablename__ = "sla_matrix"
    priority: Mapped[str] = mapped_column(String(4), primary_key=True)
    category: Mapped[str] = mapped_column(String(32), primary_key=True)
    first_response_minutes: Mapped[int] = mapped_column(Integer)
    resolution_target_minutes: Mapped[int] = mapped_column(Integer)
    escalation_to_l2_minutes: Mapped[int] = mapped_column(Integer)


class KnownIssueRow(Base):
    __tablename__ = "known_issues"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    system: Mapped[str] = mapped_column(Text, index=True)
    version: Mapped[str] = mapped_column(Text)
    release_date: Mapped[str] = mapped_column(Text)
    known_bugs: Mapped[str] = mapped_column(Text)
    patch_available: Mapped[str] = mapped_column(Text)
    notes: Mapped[str] = mapped_column(Text)


# --- Ticketing system stand-in ------------------------------------------------------------


class TicketRow(Base):
    __tablename__ = "tickets"
    ticket_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    store_id: Mapped[str] = mapped_column(String(16), index=True)
    store_name: Mapped[str] = mapped_column(Text, default="")
    submitted_by: Mapped[str] = mapped_column(Text, default="")
    contact_phone: Mapped[str] = mapped_column(Text, default="")
    date_opened: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    priority: Mapped[str] = mapped_column(String(4), default="")
    category: Mapped[str] = mapped_column(Text, default="")
    subcategory: Mapped[str] = mapped_column(Text, default="")
    subject: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    asset_id: Mapped[str] = mapped_column(Text, default="")
    system_version: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    escalation_flag: Mapped[bool | None] = mapped_column(Boolean)
    related_tickets: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    resolution_notes: Mapped[str | None] = mapped_column(Text)
    pack_status: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16), default="sample")
    owner_level: Mapped[str] = mapped_column(String(4), default="L1")
    # L1's and L2's queues pick tickets by status, every few seconds, out of every ticket there is.
    status: Mapped[str] = mapped_column(String(24), default="open", index=True)
    created_at: Mapped[datetime] = _now()


class TicketEventRow(Base):
    __tablename__ = "ticket_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[str] = mapped_column(ForeignKey("tickets.ticket_id"), index=True)
    timestamp: Mapped[datetime] = _now()
    actor: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(24))
    note: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


# --- Knowledge index ----------------------------------------------------------------------


class KbDocumentRow(Base):
    __tablename__ = "kb_documents"
    doc_id: Mapped[str] = mapped_column(Text, primary_key=True)
    doc_type: Mapped[str] = mapped_column(String(24))
    device_family: Mapped[str] = mapped_column(String(24), index=True)
    title: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    word_count: Mapped[int] = mapped_column(Integer)
    source_dir: Mapped[str] = mapped_column(String(16), default="pack")
    indexed_at: Mapped[datetime] = _now()


class KbChunkRow(Base):
    __tablename__ = "kb_chunks"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    doc_id: Mapped[str] = mapped_column(ForeignKey("kb_documents.doc_id", ondelete="CASCADE"), index=True)
    heading_path: Mapped[str] = mapped_column(Text)
    ordinal: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', coalesce(heading_path, '') || ' ' || coalesce(content, ''))", persisted=True),
    )
    embedding: Mapped[list[float] | None] = mapped_column(VECTOR(EMBEDDING_DIM), nullable=True)
    __table_args__ = (
        Index("ix_kb_chunks_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_kb_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


# --- Runs, steps and recording ------------------------------------------------------------


class RunRow(Base):
    __tablename__ = "runs"
    run_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    ticket_id: Mapped[str] = mapped_column(ForeignKey("tickets.ticket_id"), index=True)
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32), index=True)
    purpose: Mapped[str] = mapped_column(String(16), default="demo")
    thread_id: Mapped[str] = mapped_column(String(40))
    hide_history: Mapped[bool] = mapped_column(Boolean, default=True)
    llm_mode: Mapped[str] = mapped_column(String(16))
    replayed: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime] = _now()
    first_question_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_reply_ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    agent_working_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    first_question_working_ms: Mapped[int | None] = mapped_column(BigInteger)
    first_reply_working_ms: Mapped[int | None] = mapped_column(BigInteger)
    human_wait_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    total_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    version_stamp: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    outcome: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    failed_step: Mapped[str | None] = mapped_column(Text)
    retry_state: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    l1_acted: Mapped[bool] = mapped_column(Boolean, default=False)
    limits_hit: Mapped[list[Any]] = mapped_column(JSONB, default=list)


class RunStepRow(Base):
    __tablename__ = "run_steps"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    step: Mapped[str] = mapped_column(String(32))
    timeline_group: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = _now()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_class: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    summary: Mapped[str] = mapped_column(Text, default="")
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    __table_args__ = (UniqueConstraint("run_id", "seq"),)


class LlmCallRow(Base):
    __tablename__ = "llm_calls"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str | None] = mapped_column(String(40), index=True)
    step: Mapped[str] = mapped_column(String(32))
    call_no: Mapped[int] = mapped_column(Integer)
    attempt: Mapped[int] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(Text)
    effort: Mapped[str] = mapped_column(String(16))
    prompt_id: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(String(16))
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    duration_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    waited_ms_before: Mapped[int] = mapped_column(BigInteger, default=0)
    outcome: Mapped[str] = mapped_column(String(24))
    error_message: Mapped[str | None] = mapped_column(Text)
    fallback_model: Mapped[str | None] = mapped_column(Text)
    llm_mode: Mapped[str] = mapped_column(String(16), default="live")
    created_at: Mapped[datetime] = _now()


class ToolCallRow(Base):
    __tablename__ = "tool_calls"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str | None] = mapped_column(String(40), index=True)
    step: Mapped[str] = mapped_column(String(32))
    tool: Mapped[str] = mapped_column(String(48))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    result_summary: Mapped[str] = mapped_column(Text, default="")
    allowed: Mapped[bool] = mapped_column(Boolean)
    duration_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = _now()


class QuestionRoundRow(Base):
    __tablename__ = "question_rounds"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="CASCADE"), index=True)
    round_no: Mapped[int] = mapped_column(Integer)
    from_step: Mapped[str] = mapped_column(String(16), default="understand")
    questions: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    answers: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    mode: Mapped[str] = mapped_column(String(16))
    screen_id: Mapped[str | None] = mapped_column(String(48))
    asked_at: Mapped[datetime] = _now()
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScreenRow(Base):
    """Every wait for a person: the store manager's screens and L1's confirmations."""

    __tablename__ = "screens"
    screen_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="CASCADE"), index=True)
    audience: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    answer: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class GuidedSessionRow(Base):
    __tablename__ = "guided_sessions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="CASCADE"), index=True)
    plan: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    current_screen_id: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16))
    path_changes: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class GuidedAnswerRow(Base):
    __tablename__ = "guided_answers"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("guided_sessions.id", ondelete="CASCADE"), index=True)
    screen_id: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(16))
    option_id: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text, default="")
    answered_at: Mapped[datetime] = _now()


# --- Approvals, automation and devices -----------------------------------------------------


class ApprovalRow(Base):
    __tablename__ = "approvals"
    approval_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    ticket_id: Mapped[str] = mapped_column(String(16), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    requested_from: Mapped[str] = mapped_column(String(24))
    policy_ref: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    decided_by: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class AutomationPolicyRow(Base):
    __tablename__ = "automation_policies"
    policy_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    automation: Mapped[str] = mapped_column(String(48), index=True)
    device_types: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    risk_level: Mapped[str] = mapped_column(String(16))
    approver_roles: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    approved_by: Mapped[str] = mapped_column(Text)
    approved_on: Mapped[str] = mapped_column(String(16))
    conditions: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(16))
    sample: Mapped[bool] = mapped_column(Boolean, default=True)


class AutomationRunRow(Base):
    __tablename__ = "automation_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    ticket_id: Mapped[str] = mapped_column(String(16), index=True)
    automation: Mapped[str] = mapped_column(String(48))
    asset_id: Mapped[str] = mapped_column(Text)
    approval_id: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(16))
    before: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    after: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    executed_at: Mapped[datetime] = _now()
    simulated: Mapped[bool] = mapped_column(Boolean, default=True)


class DeviceStatusRow(Base):
    __tablename__ = "device_status"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    asset_id: Mapped[str] = mapped_column(Text, index=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    printer_detected: Mapped[bool] = mapped_column(Boolean)
    print_service_state: Mapped[str] = mapped_column(String(16))
    queued_jobs: Mapped[int] = mapped_column(Integer)
    last_successful_print_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    simulated: Mapped[bool] = mapped_column(Boolean, default=True)


class HandoffRow(Base):
    __tablename__ = "handoffs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    ticket_id: Mapped[str] = mapped_column(String(16), index=True)
    asset_id: Mapped[str] = mapped_column(Text, default="")
    error_text: Mapped[str] = mapped_column(Text, default="")
    steps_tried: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    store_impact: Mapped[str] = mapped_column(Text, default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    recommendation: Mapped[str] = mapped_column(Text, default="")
    complete: Mapped[bool] = mapped_column(Boolean, default=False)
    missing_fields: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    changed_by_l1: Mapped[bool] = mapped_column(Boolean, default=False)
    check_state: Mapped[str] = mapped_column(String(16), default="not_checked")
    sent_to_l2_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    l2_report: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _now()


class ActionKeyRow(Base):
    """Makes actions safe to repeat: a repeat with the same key returns the first result."""

    __tablename__ = "action_keys"
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    action: Mapped[str] = mapped_column(String(48))
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _now()


# --- Money, audit and evaluation -----------------------------------------------------------


class SpendLedgerRow(Base):
    __tablename__ = "spend_ledger"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    purpose: Mapped[str] = mapped_column(String(16))
    run_id: Mapped[str | None] = mapped_column(String(40), index=True)
    model: Mapped[str] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = _now()


class SpendTotalRow(Base):
    """The running total of the ledger for each purpose, so the spending cap reads a few rows and not every call."""

    __tablename__ = "spend_totals"
    purpose: Mapped[str] = mapped_column(String(16), primary_key=True)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)


class AuditRow(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = _now()
    category: Mapped[str] = mapped_column(String(24), index=True)
    kind: Mapped[str] = mapped_column(String(48))
    actor_role: Mapped[str] = mapped_column(String(24))
    run_id: Mapped[str | None] = mapped_column(String(40))
    ticket_id: Mapped[str | None] = mapped_column(String(16))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class ScorecardRunRow(Base):
    __tablename__ = "scorecard_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(Text)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="running")
    started_at: Mapped[datetime] = _now()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScorecardResultRow(Base):
    __tablename__ = "scorecard_results"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    scorecard_run_id: Mapped[int] = mapped_column(ForeignKey("scorecard_runs.id", ondelete="CASCADE"), index=True)
    ticket_id: Mapped[str] = mapped_column(String(16))
    run_id: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16))
    prediction: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    checks: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _now()
