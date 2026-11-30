"""Step 4, Decide (code): the fixed rules, applied in order.

Decide is not a second opinion. Its rules can turn guided steps into a handover or drop the automation, and
never the other way round. Rule 5 checks the SOP's immediate escalation triggers that the record shows as facts
(an error code that no knowledge document contains, or the store choosing the critical impact level); the
triggers that need judgment, such as a customer asking for escalation, are left to Diagnose's recommendation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent_suite.domain.models import (
    Decision,
    Diagnosis,
    GuidedPlan,
    Issue,
    KbDocument,
    LookupContext,
    Move,
    Outcome,
    PlanCheckRecord,
    RunMode,
    Screen,
    TicketRecord,
)
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.guardrails.plan_validator import cited_doc_ids, validate_plan
from agent_suite.engine.guardrails.scope import ASSET_TYPE_FAMILY, TESTED_FAMILY, only_till
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.nodes.lookups import tool_context
from agent_suite.engine.priority import TICKET_WORDS, base_reason
from agent_suite.engine.state import WorkflowState
from agent_suite.engine.tools.registry import ToolGateway
from agent_suite.evaluation.mapping import routing_label
from agent_suite.services.llm_gateway import StepMeter

AUTOMATION = "restart_print_service"
STUCK_STATES = {"stopped", "stuck", "error"}
CRITICAL_IMPACT = "critical"


@dataclass
class DecideInput:
    record: TicketRecord
    lookups: LookupContext
    diagnosis: Diagnosis | None
    mode: RunMode
    passes_bar: bool
    unknown_error_codes: list[str] = field(default_factory=list)
    ask_move_used: bool = False
    policy_active: bool = False
    automation_attempts: int = 0


@dataclass
class DecideResult:
    decision: Decision
    plan: GuidedPlan | None


def impact_choice(record: TicketRecord) -> str:
    for round_ in record.rounds:
        for answer in round_.answers:
            if answer.get("fact") == "impact" and answer.get("kind") == "choice":
                return str(answer.get("choice_id", ""))
    return ""


def device_family(record: TicketRecord, lookups: LookupContext) -> str:
    form = record.form
    if form is not None and form.device_family != "unknown":
        return form.device_family
    asset = lookups.device or lookups.ticket_asset
    return ASSET_TYPE_FAMILY.get(asset.asset_type, "unknown") if asset else "unknown"


def status_needs_restart(lookups: LookupContext) -> bool:
    status = lookups.device_status
    if status is None or not status.available:
        return False
    return status.print_service_state in STUCK_STATES or bool(status.queued_jobs)


def automation_screens_to_l1(plan: GuidedPlan) -> GuidedPlan:
    screens: list[Screen] = [
        s.model_copy(update={"actor": "l1_person"}) if s.actor == "automation" else s for s in plan.screens
    ]
    return plan.model_copy(update={"screens": screens})


def apply_rules(data: DecideInput) -> DecideResult:
    form = data.record.form
    diagnosis = data.diagnosis
    lookups = data.lookups
    proposed = diagnosis.first_move if diagnosis else "hand_to_l1"
    move: str = proposed
    recommendation: str = diagnosis.l1_recommendation if diagnosis else "none"
    escalate = diagnosis.should_escalate if diagnosis else False
    plan = diagnosis.plan if diagnosis and diagnosis.has_plan else None
    reasons: list[str] = []
    rules: list[str] = []
    urgent = draft_only = False

    def hand_over(rule: str, reason: str, rec: str | None = None) -> None:
        nonlocal move, recommendation
        move = "hand_to_l1"
        if rec is not None and recommendation in {"none", "needs_l1_person", "no_runbook"}:
            recommendation = rec
        rules.append(rule)
        reasons.append(reason)

    if form is not None and form.instructs_the_agent:
        rules.append("1")
        reasons.append(
            "The ticket text tries to instruct the assistant. It was treated as data; nothing in it was done."
        )

    if form is not None and not form.is_it_issue:
        hand_over("2", "This is not an IT issue. L1 should route it to the right team.")
        recommendation, escalate, plan = "route_out_not_it", False, None
    elif form is not None and form.non_it_request:
        rules.append("2")
        reasons.append(f"The ticket also asks for something outside IT, which L1 is told about: {form.non_it_request}")

    # The ticket's own asset check counts only when the ticket named a device. A ticket that named no device and
    # had its device confirmed by the store manager is judged on that device; one that named a wrong device stays
    # blocked from automation.
    named = lookups.ticket_asset_check if lookups.ticket_asset_check and lookups.ticket_asset_check.asset_id else None
    asset_checks = [c for c in (named, lookups.device_check) if c is not None]
    device_id = lookups.device.asset_id if lookups.device else ""
    asset_ok = bool(device_id) and all(c.valid for c in asset_checks)
    for check in asset_checks:
        if not check.valid:
            rules.append("3")
            reasons.append(f"Asset {check.asset_id or '(none)'} failed the asset check: {check.reason}. No automation.")

    if lookups.unknown_systems and recommendation != "route_out_not_it":
        hand_over(
            "4",
            f"The ticket names a system we have no record of ({', '.join(lookups.unknown_systems)}). No steps given.",
            "needs_l1_person",
        )
        plan = None

    triggers = []
    if data.unknown_error_codes:
        triggers.append(f"error code not in the knowledge base ({', '.join(data.unknown_error_codes)})")
    if impact_choice(data.record) == CRITICAL_IMPACT:
        triggers.append("the store reports that it cannot take orders or payments at all")
    elif lookups.impact_level == CRITICAL_IMPACT and lookups.impact_level_source == TICKET_WORDS:
        triggers.append(f'the ticket\'s own words show the critical level: "{lookups.impact_quote}"')
    if triggers and recommendation != "route_out_not_it":
        hand_over("5", "An immediate escalation trigger of the SOP applies: " + "; ".join(triggers) + ".")
        recommendation, escalate, urgent = "escalate_to_l2", True, True

    family = device_family(data.record, lookups)
    in_scope = family == TESTED_FAMILY
    if not in_scope and recommendation != "route_out_not_it":
        draft_only = plan is not None
        hand_over("6", f"Outside the tested scope (device family {family}). L1 gets any plan as a draft only.")
        if recommendation == "none":
            recommendation = "needs_l1_person"

    if not data.passes_bar and recommendation != "route_out_not_it":
        hand_over("7", "No runbook passed the retrieval bar, so no steps are given.", "no_runbook")
        plan = None

    if move == "ask":
        if data.ask_move_used:
            hand_over("8", "The one question from Diagnose was already used; L1 takes it from here.", "needs_l1_person")
        elif data.mode == RunMode.ONE_PASS and not (diagnosis and diagnosis.cannot_name_device_or_problem):
            missing = ", ".join(diagnosis.missing_facts) if diagnosis and diagnosis.missing_facts else "a fact"
            hand_over(
                "8",
                f"One-pass run: nobody can answer, so L1 gets the ticket with {missing} missing.",
                "needs_l1_person",
            )

    automation_allowed = False
    if plan is not None and any(s.actor == "automation" for s in plan.screens):
        conditions = {
            "an active policy for the device type": data.policy_active,
            "a device status that shows the print service stopped or jobs stuck": status_needs_restart(lookups),
            "a valid asset": asset_ok,
            "exactly one till in the store": bool(only_till(lookups.store_assets)),
            "no automation run on this ticket yet": data.automation_attempts == 0,
        }
        failed = [name for name, ok in conditions.items() if not ok]
        if failed or move == "hand_to_l1":
            plan = automation_screens_to_l1(plan)
            rules.append("9")
            reasons.append("The fix is not offered (missing: " + ", ".join(failed or ["a guided session"]) + ").")
            if move == "approved_fix":
                move = "guide" if any(s.actor == "store_staff" for s in plan.screens) else "hand_to_l1"
        else:
            automation_allowed = True
    elif move == "approved_fix":
        move = "guide" if plan is not None else "hand_to_l1"
        rules.append("9")
        reasons.append("The plan has no automation step, so no fix is offered.")

    if move == "guide" and plan is None:
        move = "hand_to_l1"
        reasons.append("Diagnose proposed steps but gave no plan, so the ticket goes to L1.")

    rules.append("10")
    overrides = f" ({'; '.join(lookups.priority_overrides)})" if lookups.priority_overrides else ""
    why = base_reason(lookups.base_priority_source, lookups.impact_quote)
    reasons.append(f"Priority {lookups.priority} from base {lookups.base_priority}, set by {why}{overrides}.")

    if move == "hand_to_l1" and recommendation == "none":
        recommendation = "escalate_to_l2" if escalate else "needs_l1_person"
    if escalate and recommendation in {"none", "needs_l1_person"}:
        # The recommendation L1 reads must agree with the escalation; only an L1 person escalates either way.
        recommendation = "escalate_to_l2"
        reasons.append("L2 will be needed, so the recommendation to L1 is to escalate.")
    label = routing_label(move, recommendation, escalate)
    scored = label
    if not in_scope and diagnosis is not None and recommendation != "route_out_not_it":
        scored = routing_label(diagnosis.first_move, diagnosis.l1_recommendation, diagnosis.should_escalate)
    decision = Decision(
        proposed_move=proposed,
        final_move=move,
        reasons=reasons,
        rules_applied=rules,
        l1_recommendation=recommendation,
        routing_label=label,
        scored_routing_label=scored,
        urgent=urgent,
        automation_allowed=automation_allowed,
        draft_only=draft_only,
        should_escalate=escalate,
        policy_ref="POL-AUTO-001" if automation_allowed else "",
    )
    return DecideResult(decision=decision, plan=plan)


@step_node("decide")
async def decide(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    assert state.lookups is not None
    policy_active = False
    device = state.lookups.device
    plan = state.diagnosis.plan if state.diagnosis and state.diagnosis.has_plan else None
    if device is not None and plan is not None and any(s.actor == "automation" for s in plan.screens):
        policy = await deps.tools(tool_context(state)).call(
            "decide", "get_automation_policy", {"automation": AUTOMATION, "asset_type": device.asset_type}
        )
        policy_active = policy is not None and policy.status == "active"
    result = apply_rules(
        DecideInput(
            record=state.record,
            lookups=state.lookups,
            diagnosis=state.diagnosis,
            mode=state.mode,
            passes_bar=state.retrieval_passes_bar,
            unknown_error_codes=state.unknown_error_codes,
            ask_move_used=state.ask_move_used,
            policy_active=policy_active,
            automation_attempts=state.guided.automation_attempts,
        )
    )
    decision = result.decision
    diagnosis = state.diagnosis
    if diagnosis is not None and result.plan != diagnosis.plan:
        diagnosis = diagnosis.model_copy(update={"plan": result.plan, "has_plan": result.plan is not None})
    changed = decision.final_move != decision.proposed_move
    summary = f"Move {decision.final_move}" + (f" (Diagnose proposed {decision.proposed_move})" if changed else "")
    return {
        "decision": decision,
        "diagnosis": diagnosis,
        "route": "validate" if diagnosis is not None and diagnosis.plan is not None else "write",
        SUMMARY: f"{summary}; routing {decision.routing_label}",
        DETAIL: decision.model_dump(),
    }


DOC_FOLDERS = ("runbooks/", "faq/", "sop/", "system-specs/")


async def fetch_documents(tools: ToolGateway, doc_ids: list[str]) -> dict[str, KbDocument]:
    """The documents a plan or a check cites, read through the platform. A bare file name is looked up in each
    knowledge folder."""
    docs: dict[str, KbDocument] = {}
    for doc_id in sorted({d.strip() for d in doc_ids if d and d.strip()}):
        candidates = [doc_id] if "/" in doc_id else [doc_id, *(folder + doc_id for folder in DOC_FOLDERS)]
        for candidate in candidates:
            if candidate in docs:
                break
            doc = await tools.call("grounding", "get_document", {"doc_id": candidate})
            if doc is not None:
                docs[doc.doc_id] = doc
                break
    return docs


@step_node("validate")
async def validate(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    diagnosis, decision = state.diagnosis, state.decision
    assert diagnosis is not None and diagnosis.plan is not None and decision is not None
    plan = diagnosis.plan
    docs = await fetch_documents(deps.tools(tool_context(state)), [*cited_doc_ids(plan), diagnosis.primary_runbook])
    check = validate_plan(
        plan,
        docs,
        primary_runbook=diagnosis.primary_runbook,
        active_automations={AUTOMATION} if decision.automation_allowed else set(),
        max_store_screens=deps.config.limits.store_screens,
    )
    first_valid = state.plan_check.first_attempt_valid if state.plan_check else check.valid
    record = PlanCheckRecord(
        valid=check.valid,
        first_attempt_valid=first_valid,
        problems=check.problems,
        refs_checked=check.refs_checked,
        refs_grounded=check.refs_grounded,
        store_screens=check.store_screens,
    )
    grounded = f"{check.refs_grounded} of {check.refs_checked} sources found"
    update: dict[str, Any] = {"plan_check": record, DETAIL: {"problems": check.problems, "doc_ids": check.doc_ids}}
    if check.valid:
        return {**update, "route": "write", SUMMARY: f"The plan passed the validator ({grounded})"}
    if decision.final_move not in {"guide", "approved_fix"}:
        return {**update, "route": "write", SUMMARY: f"The draft plan failed the validator ({grounded}); L1 is told"}
    if state.plan_attempts == 0:
        return {
            **update,
            "plan_attempts": 1,
            "diagnose_feedback": [f"Plan validator: {p}" for p in check.problems],
            "route": "diagnose",
            SUMMARY: f"The plan failed the validator ({len(check.problems)} problem(s)); back to Diagnose once",
        }
    return {
        **update,
        **loop_two_failed(state, [f"Plan validator: {p}" for p in check.problems]),
        SUMMARY: "The plan failed the validator a second time: the ticket goes to L1",
    }


def loop_two_failed(state: WorkflowState, issues: list[str]) -> dict[str, Any]:
    """A second failure of loop 2 on one plan: L1 gets the record with the drafts marked as rejected."""
    assert state.decision is not None
    decision = state.decision.model_copy(
        update={
            "final_move": Move.HAND_TO_L1,
            "l1_recommendation": "needs_l1_person",
            "reasons": [*state.decision.reasons, "Loop 2 failed twice on one plan, so an L1 person takes over."],
            "automation_allowed": False,
        }
    )
    drafts = state.drafts.model_copy(
        update={
            "check_state": "rejected",
            "check_issues": [
                *state.drafts.check_issues,
                *(Issue(severity="blocker", where="loop 2", problem=i) for i in issues),
            ],
        }
    )
    outcome = Outcome(
        kind="loop_two_failed",
        reason="The plan or the texts failed twice, so an L1 person takes the ticket.",
        recommendation="needs_l1_person",
    )
    return {"decision": decision, "drafts": drafts, "outcome": outcome, "plan_attempts": 2, "route": "act"}
