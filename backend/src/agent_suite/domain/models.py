"""Pydantic models shared by the workflow, the platform stand-in and the API.

The model-step outputs (UnderstandForm, Diagnosis, the writer outputs, CheckResult and AnswerReading)
are sent to Claude as structured-output schemas. They keep optional fields to a minimum, use empty
strings and lists instead of null where they can, and have no recursive types.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class RunMode(StrEnum):
    INTERACTIVE = "interactive"
    ONE_PASS = "one_pass"


class RunStatus(StrEnum):
    RUNNING = "running"
    WAITING_STORE = "waiting_store"
    WAITING_APPROVAL = "waiting_approval"
    WAITING_L1 = "waiting_l1"
    WAITING_L2 = "waiting_l2"
    COMPLETED = "completed"
    FAILED = "failed"
    ASSISTANT_UNAVAILABLE = "assistant_unavailable"


class TicketSource(StrEnum):
    SAMPLE = "sample"
    FORM = "form"
    IMPORT = "import"
    FREE_TEXT = "free_text"


class TicketStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    WAITING_CLOSURE = "waiting_closure"
    WITH_L1 = "with_l1"
    ESCALATED = "escalated"
    RESOLVED = "resolved"
    CLOSED = "closed"
    ROUTED_OUT = "routed_out"


class Actor(StrEnum):
    STORE_MANAGER = "Store Manager"
    AI_ASSISTANT = "AI Assistant"
    L1_AGENT = "L1 Agent"
    L2_ENGINEER = "L2 Engineer"
    SYSTEM = "System"


class EventKind(StrEnum):
    HISTORY = "history"
    COMMENT = "comment"  # a message to the store: the store page shows these
    INTERNAL_NOTE = "internal_note"  # a note between L1 and L2: the store page never shows these
    STATUS_CHANGE = "status_change"
    QUESTION = "question"
    APPROVAL = "approval"
    HANDOVER = "handover"
    ESCALATION = "escalation"
    CLOSURE = "closure"


class Role(StrEnum):
    STORE_MANAGER = "store_manager"
    L1 = "l1"
    L2 = "l2"
    REVIEWER = "reviewer"


class Move(StrEnum):
    GUIDE = "guide"
    APPROVED_FIX = "approved_fix"
    ASK = "ask"
    HAND_TO_L1 = "hand_to_l1"


DeviceFamily = Literal["receipt_printer", "pos_terminal", "network", "kiosk", "soft_serve", "online_orders", "unknown"]
CategoryFromText = Literal["POS", "Soft Serve", "Online Orders", "Wi-Fi / Network", "Printers", "Kiosks", "Unknown"]
L1Recommendation = Literal["none", "escalate_to_l2", "route_out_not_it", "needs_l1_person", "no_runbook"]
FactName = Literal["device", "error", "steps_tried", "impact", "problem"]
# The four impact levels of the escalation procedure (step 4), and unknown when the ticket does not say one plainly.
ImpactLevel = Literal["critical", "high", "medium", "low", "unknown"]

# ---------------------------------------------------------------------------
# Tickets and reference data
# ---------------------------------------------------------------------------


class HistoryEntry(BaseModel):
    timestamp: str = ""
    actor: str = ""
    note: str = ""


class Ticket(BaseModel):
    """A ticket in the data pack's format, plus the fields the POC adds."""

    model_config = ConfigDict(extra="ignore")

    ticket_id: str
    store_id: str = ""
    store_name: str = ""
    submitted_by: str = ""
    contact_phone: str = ""
    date_opened: datetime | None = None
    priority: str = ""
    category: str = ""
    subcategory: str = ""
    subject: str = ""
    description: str = ""
    asset_id: str = ""
    system_version: str = ""
    tags: list[str] = Field(default_factory=list)
    escalation_flag: bool | None = None
    related_tickets: list[str] = Field(default_factory=list)
    ticket_history: list[HistoryEntry] = Field(default_factory=list)
    resolution_notes: str | None = None
    status: str = ""
    source: TicketSource = TicketSource.SAMPLE


class Store(BaseModel):
    store_id: str
    store_name: str
    city: str
    neighborhood: str
    store_type: str
    region_manager: str
    support_phone: str


class Asset(BaseModel):
    asset_id: str
    store_id: str
    asset_type: str
    make: str
    model: str
    system_version: str
    serial_number: str
    install_date: str
    last_service_date: str
    warranty_expiry: str


class SlaTarget(BaseModel):
    priority: str
    category: str
    first_response_minutes: int
    resolution_target_minutes: int
    escalation_to_l2_minutes: int


class KnownIssue(BaseModel):
    system: str
    version: str
    release_date: str
    known_bugs: str
    patch_available: str
    notes: str


class DeviceStatus(BaseModel):
    asset_id: str
    available: bool
    printer_detected: bool | None = None
    print_service_state: str = ""
    queued_jobs: int | None = None
    last_successful_print_at: str = ""
    observed_at: str = ""
    simulated: bool = True
    note: str = ""


class AutomationPolicy(BaseModel):
    policy_id: str
    automation: str
    device_types: list[str]
    risk_level: str
    approver_roles: list[str]
    approved_by: str
    approved_on: str
    conditions: list[str]
    status: Literal["active", "suspended"]
    sample: bool = True


class RelatedTicket(BaseModel):
    """An earlier ticket as a real L1 agent would read it: with its notes, without name and phone."""

    ticket_id: str
    date_opened: str
    subject: str
    category: str
    subcategory: str
    asset_id: str
    status: str
    resolution_notes: str
    ticket_history: list[HistoryEntry]


# ---------------------------------------------------------------------------
# Knowledge
# ---------------------------------------------------------------------------


class SearchSection(BaseModel):
    heading_path: str
    excerpt: str
    score: float


class SearchHit(BaseModel):
    doc_id: str
    title: str
    doc_type: str
    device_family: str
    score: float
    keyword_hit: bool
    vector_similarity: float
    sections: list[SearchSection]


class SearchResult(BaseModel):
    query: str
    keyword_only: bool
    passes_bar: bool
    hits: list[SearchHit]


class DocumentSection(BaseModel):
    heading_path: str
    content: str


class KbDocument(BaseModel):
    doc_id: str
    title: str
    doc_type: str
    device_family: str
    content: str
    content_hash: str
    headings: list[str]


# ---------------------------------------------------------------------------
# Model step outputs (structured outputs)
# ---------------------------------------------------------------------------


class SourceRef(BaseModel):
    doc_id: str
    heading_path: str
    quote: str


class FactState(BaseModel):
    status: Literal["known", "none", "not_sure", "unknown"]
    source: Literal["ticket", "lookup", "store_answer", "none"]


class UnderstandForm(BaseModel):
    one_line_summary: str
    problem_in_store_words: str
    is_it_issue: bool
    non_it_request: str
    device_family: DeviceFamily
    category_from_text: CategoryFromText
    category_matches_field: bool
    device_asset_id: str
    device: FactState
    error_texts: list[str]
    error: FactState
    steps_already_tried: list[str]
    steps_tried: FactState
    store_impact: str
    impact: FactState
    # The level the ticket's own words show, and those words exactly as written. Code uses the level only when the
    # words are found in the ticket, so a level without the store's words behind it never sets the priority.
    impact_level: ImpactLevel
    impact_quote: str
    symptoms: list[str]
    urgency_signals: list[str]
    mentioned_asset_ids: list[str]
    mentioned_systems: list[str]
    mentioned_ticket_ids: list[str]
    claims_to_verify: list[str]
    open_questions: list[str]
    abusive_language: bool
    instructs_the_agent: bool

    @model_validator(mode="before")
    @classmethod
    def _older_forms(cls, data: Any) -> Any:
        """Forms saved before 26 November 2026 have no impact level. They are read as unknown, so a waiting run still
        loads. The two fields stay required in the schema the model gets."""
        if isinstance(data, dict) and "impact_level" not in data:
            return {**data, "impact_level": "unknown", "impact_quote": data.get("impact_quote", "")}
        return data


class Choice(BaseModel):
    id: str
    label: str
    asset_id: str


class AskQuestion(BaseModel):
    fact: FactName
    text: str
    choices: list[Choice]


class RoundChoice(Choice):
    """A choice on a question screen, with the data it came from when it has one (a spec sheet's light row)."""

    source: SourceRef | None = None


class RoundQuestion(AskQuestion):
    """A question as the store manager sees it. Code writes it from configs/question_choices.yaml and the data;
    other_label names the free-text answer and other_hint is the hint in its text box."""

    choices: list[RoundChoice]  # type: ignore[assignment]
    other_label: str = "Something else"
    other_hint: str = ""


class AskFact(BaseModel):
    """One fact the Understand agent asks about. The agent names the fact and, for the device and the impact,
    what the ticket points to. Code writes the question and its choices, so no model text reaches the screen."""

    fact: FactName
    device_type: str
    suggestion: str


class AskInput(BaseModel):
    questions: list[AskFact]
    # The asset id of the device the agent has settled on from the ticket or the answers so far, or "". Code uses
    # it for the next question only if it is a store device the store manager was shown in this run.
    settled_device: str


class Evidence(BaseModel):
    fact: str
    source: SourceRef


class NextRef(BaseModel):
    kind: Literal["screen", "resolved", "handover", "replan"]
    screen_id: str
    reason: str


class PlanLine(BaseModel):
    text: str
    source: SourceRef


class Option(BaseModel):
    id: str
    label: str
    source: SourceRef
    next: NextRef


class Question(BaseModel):
    text: str
    source: SourceRef
    options: list[Option]


class Screen(BaseModel):
    id: str
    actor: Literal["store_staff", "automation", "l1_person"]
    title: str
    lines: list[PlanLine]
    has_question: bool
    question: Question | None
    on_done: NextRef


class GuidedPlan(BaseModel):
    runbook: str
    start_screen_id: str
    screens: list[Screen]


class Diagnosis(BaseModel):
    likely_cause: str
    reasoning_summary: str
    primary_runbook: str
    supporting_docs: list[str]
    evidence: list[Evidence]
    steps_already_tried: list[str]
    missing_facts: list[str]
    cannot_name_device_or_problem: bool
    first_move: Literal["guide", "approved_fix", "ask", "hand_to_l1"]
    ask: list[AskQuestion]
    l1_recommendation: L1Recommendation
    should_escalate: bool
    has_plan: bool
    plan: GuidedPlan | None


class StoreMessage(BaseModel):
    text: str


class L1Note(BaseModel):
    what_the_store_reported: str
    what_the_assistant_found: str
    what_was_done: list[str]
    still_open: list[str]
    recommendation: str


class HandoffText(BaseModel):
    summary: str
    recommendation: str


class AnswerReading(BaseModel):
    fits: bool
    option_id: str


class Issue(BaseModel):
    severity: Literal["blocker", "warning"]
    where: str
    problem: str


class CheckResult(BaseModel):
    passed: bool
    issues: list[Issue]
    steps_checked: int
    steps_grounded: int


# ---------------------------------------------------------------------------
# Models built by code
# ---------------------------------------------------------------------------


class AssetCheck(BaseModel):
    asset_id: str
    exists: bool
    same_store: bool
    right_type: bool
    valid: bool
    reason: str


class LookupContext(BaseModel):
    store: Store | None = None
    ticket_asset: Asset | None = None
    ticket_asset_check: AssetCheck | None = None
    device: Asset | None = None
    device_check: AssetCheck | None = None
    store_assets: list[Asset] = Field(default_factory=list)
    category_used: str = ""
    sla: SlaTarget | None = None
    base_priority: str = "P3"
    base_priority_source: str = ""
    # The impact level that counts for the priority and Decide's rule 5: the store manager's choice, or the level of the
    # ticket's own words (impact_quote). Empty when neither is known.
    impact_level: str = ""
    impact_level_source: str = ""
    impact_quote: str = ""
    priority: str = "P3"
    priority_overrides: list[str] = Field(default_factory=list)
    related_tickets: list[RelatedTicket] = Field(default_factory=list)
    same_issue_count_30_days: int = 0
    known_issues: list[KnownIssue] = Field(default_factory=list)
    device_status: DeviceStatus | None = None
    unknown_systems: list[str] = Field(default_factory=list)
    in_tested_scope: bool = False
    description_cut: bool = False
    contacts_masked: bool = False


class QuestionRoundRecord(BaseModel):
    round_no: int
    questions: list[RoundQuestion]
    answers: list[dict[str, Any]] = Field(default_factory=list)
    mode: Literal["asked", "would_ask"] = "asked"
    from_step: Literal["understand", "diagnose"] = "understand"
    screen_id: str = ""


class TicketRecord(BaseModel):
    form: UnderstandForm | None = None
    rounds: list[QuestionRoundRecord] = Field(default_factory=list)
    complete: bool = False
    completed_how: Literal["from_ticket", "after_questions", "not_complete", ""] = ""
    missing_facts: list[str] = Field(default_factory=list)


class Decision(BaseModel):
    proposed_move: Move
    final_move: Move
    reasons: list[str] = Field(default_factory=list)
    rules_applied: list[str] = Field(default_factory=list)
    l1_recommendation: L1Recommendation = "none"
    routing_label: str = "l1_guided"
    scored_routing_label: str = "l1_guided"
    urgent: bool = False
    automation_allowed: bool = False
    draft_only: bool = False
    should_escalate: bool = False
    policy_ref: str = ""


class PlanCheckRecord(BaseModel):
    """The plan validator's result, kept in the state for the checks summary and the scorecard."""

    valid: bool
    first_attempt_valid: bool = True
    problems: list[str] = Field(default_factory=list)
    refs_checked: int = 0
    refs_grounded: int = 0
    store_screens: int = 0


class CheckLine(BaseModel):
    name: str
    result: str
    ok: bool


class ChecksSummary(BaseModel):
    lines: list[CheckLine] = Field(default_factory=list)


class Handoff(BaseModel):
    asset_id: str = ""
    error_text: str = ""
    steps_tried: list[str] = Field(default_factory=list)
    store_impact: str = ""
    summary: str = ""
    recommendation: str = ""
    complete: bool = False
    missing_fields: list[str] = Field(default_factory=list)


class Drafts(BaseModel):
    store_message: StoreMessage | None = None
    l1_note: L1Note | None = None
    handoff_text: HandoffText | None = None
    # store_passed: the store's texts and plan passed Check, the L1 note or the handoff did not.
    check_state: Literal["passed", "store_passed", "rejected", "not_checked", "pending"] = "pending"
    check_issues: list[Issue] = Field(default_factory=list)


class GuidedAnswerRecord(BaseModel):
    screen_id: str
    action: str
    option_id: str = ""
    text: str = ""
    at: str = ""


class GuidedSessionState(BaseModel):
    plan: GuidedPlan | None = None
    current_screen_id: str = ""
    screens_shown: int = 0
    answers: list[GuidedAnswerRecord] = Field(default_factory=list)
    status: Literal["not_started", "active", "resolved", "stopped", "handover"] = "not_started"
    stop_reason: str = ""
    started_at: str = ""
    path_changes: int = 0
    automation_attempts: int = 0
    tried_screen_ids: list[str] = Field(default_factory=list)


class Outcome(BaseModel):
    kind: str = ""
    reason: str = ""
    recommendation: L1Recommendation = "none"
    ticket_status: str = ""
    closing_pass: bool = False
    note: str = ""


class StepError(BaseModel):
    step: str
    error_class: str
    message: str
    at: str
