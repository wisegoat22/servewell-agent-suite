// Types for the backend's /api/v1 responses, written by hand to match backend/src/agent_suite/api/schemas.

export type Role = "store_manager" | "l1" | "l2" | "reviewer";

export interface SourceRef {
  doc_id: string;
  heading_path: string;
  quote: string;
}

export interface ScreenLine {
  text: string;
  sources: SourceRef[];
  already_tried: boolean;
}

export interface ScreenChoice {
  id: string;
  label: string;
  asset_id: string;
}

export interface ScreenQuestion {
  id: string;
  fact: string;
  text: string;
  choices: ScreenChoice[];
  source: SourceRef | null;
  /** The free-text answer: its label on screen and the hint in its text box. */
  other_label?: string;
  other_hint?: string;
}

export type ScreenKind =
  | "question"
  | "steps"
  | "approval"
  | "no_runbook"
  | "waiting_l1"
  | "closed"
  | "unavailable"
  | "l1_wait"
  | "l2_wait";

export interface ApprovalCardData {
  automation: string;
  what_happens: string;
  target_asset_id: string;
  printer_asset_id: string;
  why: string;
  interrupts: string;
  policy_ref: string;
  policy_sample: boolean;
  expires_at: string;
}

export interface Screen {
  screen_id: string;
  run_id: string;
  ticket_id: string;
  audience: "store" | "l1" | "l2";
  kind: ScreenKind;
  step_number: number;
  steps_total_estimate: number;
  actor: string;
  title: string;
  lines: ScreenLine[];
  questions: ScreenQuestion[];
  buttons: string[];
  expires_at: string | null;
  assistant_line: string;
  approval: ApprovalCardData | null;
  extra: Record<string, unknown>;
}

export interface AnswerEntry {
  question_id: string;
  kind: "choice" | "other" | "not_sure";
  choice_id?: string;
  text?: string;
}

export interface Answer {
  screen_id: string;
  action: string;
  entries: AnswerEntry[];
  note?: string;
  data?: Record<string, unknown>;
}

export interface RetryState {
  step?: string;
  next_attempt?: number;
  of_attempts?: number;
  next_attempt_at?: string;
}

export interface CheckLine {
  name: string;
  result: string;
  ok: boolean;
}

export type CaseRecord = Record<string, unknown> & {
  record?: {
    form: Record<string, unknown> | null;
    complete: boolean;
    completed_how: string;
    missing_facts: string[];
    rounds: {
      round_no: number;
      mode: string;
      from_step: string;
      questions: { text: string; fact: string }[];
      answers: { question?: string; answer?: string }[];
    }[];
  };
  lookups?: {
    device_status: (Record<string, unknown> & { simulated?: boolean; available?: boolean }) | null;
    priority: string;
    priority_overrides: string[];
    asset_check: { valid: boolean; reason: string } | null;
    store: { store_name: string; city: string; store_type: string } | null;
    sla: {
      first_response_minutes: number;
      resolution_target_minutes: number;
      escalation_to_l2_minutes: number;
    } | null;
  } | null;
  decision?: {
    proposed_move: string;
    final_move: string;
    reasons: string[];
    rules_applied: string[];
    l1_recommendation: string;
    routing_label: string;
    urgent: boolean;
    draft_only: boolean;
    should_escalate: boolean;
  } | null;
  diagnosis?: {
    likely_cause: string;
    primary_runbook: string;
    should_escalate: boolean;
    first_move: string;
  } | null;
  drafts?: DraftsView;
  closing_drafts?: DraftsView | null;
  plan?: {
    runbook: string;
    screens: { id: string; actor: string; title: string; lines: { text: string; source: SourceRef }[] }[];
  } | null;
  session?: {
    status: string;
    stop_reason: string;
    answers: { screen_id: string; action: string; option_id: string; text: string }[];
    automation: Record<string, unknown>;
  };
  outcome?: { kind: string; reason: string; recommendation: string } | null;
};

export interface DraftsView {
  check_state: string;
  store_message: string;
  l1_note: {
    what_the_store_reported: string;
    what_the_assistant_found: string;
    what_was_done: string[];
    still_open: string[];
    recommendation: string;
  } | null;
  handoff_text: { summary: string; recommendation: string } | null;
  issues: { severity: string; where: string; problem: string }[];
}

/** A message to the store and who sent it, oldest first in a run's list. */
export interface StoreMessage {
  author: "assistant" | "l1" | "l2";
  text: string;
}

export interface RunView {
  run_id: string;
  ticket_id: string;
  status: string;
  mode: string;
  purpose: string;
  llm_mode: string;
  replayed: boolean;
  retry_state: RetryState;
  outcome: { kind?: string; reason?: string; recommendation?: string };
  l1_acted: boolean;
  progress: string[];
  store_messages: StoreMessage[];
  case: CaseRecord | null;
  checks: CheckLine[];
  numbers: Record<string, unknown> | null;
}

export interface ScreenView {
  run_status: string;
  screen: Screen | null;
}

export interface StepEvent {
  type: string;
  run_id: string;
  seq: number;
  step: string;
  group: string;
  status: string;
  summary: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  cost_usd?: number;
  detail?: Record<string, unknown>;
}

export interface SampleTicket {
  ticket_id: string;
  store_id: string;
  subject: string;
  category: string;
  subcategory: string;
  kind: string;
  description: string;
  asset_id: string;
  submitted_by: string;
  contact_phone: string;
}

export interface StoreSummary {
  store_id: string;
  name: string;
  city: string;
  store_type: string;
}

export interface Asset {
  asset_id: string;
  asset_type: string;
  make: string;
  model: string;
}

export interface QueueItem {
  ticket_id: string;
  store_id: string;
  subject: string;
  status: string;
  priority: string;
  run_id: string;
  recommendation: string;
  urgent: boolean;
  updated_at: string;
}

export interface QueueView {
  groups: Record<string, QueueItem[]>;
  assistant: string;
}

export interface HandoffView {
  asset_id: string;
  error_text: string;
  steps_tried: string[];
  store_impact: string;
  summary: string;
  recommendation: string;
  complete: boolean;
  missing_fields: string[];
  check_state?: string;
  changed_by_l1?: boolean;
}

export interface L1TicketView {
  ticket: Record<string, unknown> & {
    ticket_id: string;
    subject: string;
    description: string;
    store_id: string;
    status: string;
  };
  run: { run_id: string; status: string; l1_acted: boolean; llm_mode: string } | null;
  case: CaseRecord | null;
  checks: CheckLine[];
  handoff: HandoffView | null;
  wait: { wait_id: string; buttons: string[]; title: string } | null;
  handover: {
    top_runbooks?: { doc_id: string; title: string; passes_bar: boolean }[];
    recommendation?: string;
  };
  timeline: StepEvent[];
  events: { timestamp: string; actor: string; kind: string; note: string }[];
  assistant: string;
}

export interface L2Item {
  ticket_id: string;
  store_id: string;
  subject: string;
  wait_id: string;
  handoff: HandoffView | null;
}

export interface RunListItem {
  run_id: string;
  ticket_id: string;
  status: string;
  mode: string;
  purpose: string;
  started_at: string;
  cost_usd: number | null;
  replayed: boolean;
  outcome: string;
}

export interface Described {
  n: number;
  mean: number | null;
  median: number | null;
  min: number | null;
  max: number | null;
}
