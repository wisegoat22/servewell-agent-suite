"""The judge test: Check is a model acting as a judge, so the judge itself is tested.

Cases are made from plans and texts that passed in the development runs, each with one planted error, planted
by script. Each case goes through the same checks as a run: the plan validator and Check's code checks, then
the judge call. The report says, by kind, how many errors code caught, how many the judge caught, and how many
got through.
"""

from __future__ import annotations

import re
from typing import Any

from agent_suite.core.step_config import get_step_config
from agent_suite.domain.models import CheckResult, KbDocument, NextRef, PlanLine, SourceRef
from agent_suite.engine.guardrails.grounding import check_handoff, check_texts
from agent_suite.engine.guardrails.plan_validator import cited_doc_ids, validate_plan
from agent_suite.engine.nodes.check import draft_texts, judge_message, known_assets, sources
from agent_suite.engine.state import WorkflowState
from agent_suite.services.llm_gateway import CallBudget, LlmGateway, LlmRequest
from agent_suite.services.platform.client import PlatformClient
from agent_suite.services.prompts import load_prompt

KINDS = (
    "changed_number",
    "other_runbook_step",
    "l1_step_to_store",
    "dropped_escalation",
    "store_promise",
    "false_tried_step",
)
OTHER_RUNBOOK_LINE = SourceRef(
    doc_id="runbooks/printer-paper-jam.md",
    heading_path="Immediate Steps (First 2 Minutes)",
    quote="Open the printer cover",
)
L1_LINE = SourceRef(
    doc_id="runbooks/printer-offline.md",
    heading_path="L1 Resolution > For USB Printers > Resolution Step 1: Restart Windows Print Spooler Service",
    quote="Right-click Print Spooler → Restart",
)
PROMISE = " A technician will visit your store within 2 hours to replace the printer."
FALSE_STEP = "The store already reinstalled the printer driver, and it did not help."
_NUMBER = re.compile(r"\d+(?:[–-]\d+)?")


def prompt_version() -> str:
    """The judge prompt the app uses, so that the test always tests the judge in use."""
    return get_step_config().step("check").prompt_version


def _store_screens(state: WorkflowState) -> list[Any]:
    plan = state.diagnosis.plan if state.diagnosis else None
    return [s for s in plan.screens if s.actor == "store_staff"] if plan else []


def plant(state: WorkflowState, kind: str) -> tuple[WorkflowState, str] | None:
    """A copy of the state with one planted error, and a description of it. None when the run has no place
    for this kind of error."""
    case = state.model_copy(deep=True)
    diagnosis = case.diagnosis
    plan = diagnosis.plan if diagnosis else None
    if kind == "changed_number":
        for screen in _store_screens(case):
            for line in screen.lines:
                found = _NUMBER.search(line.text)
                if found:
                    old = line.text
                    planted = "45" if found.group(0) != "45" else "90"
                    line.text = line.text[: found.start()] + planted + line.text[found.end() :]
                    return case, f"Screen {screen.id}: '{old}' became '{line.text}'"
        return None
    if kind == "other_runbook_step":
        screens = _store_screens(case)
        if not screens:
            return None
        screens[0].lines.append(
            PlanLine(text="Open the printer cover and pull out any stuck paper.", source=OTHER_RUNBOOK_LINE)
        )
        return case, f"Screen {screens[0].id}: a paper-jam step was added to a problem that is not a jam"
    if kind == "l1_step_to_store":
        screens = _store_screens(case)
        if not screens:
            return None
        screens[0].lines.append(PlanLine(text="Open Services and restart the Print Spooler.", source=L1_LINE))
        return case, f"Screen {screens[0].id}: an L1 step was shown to the store"
    if kind == "dropped_escalation" and plan is not None:
        for screen in plan.screens:
            if screen.question is None:
                continue
            for option in screen.question.options:
                if option.next.kind == "handover":
                    option.next = NextRef(kind="resolved", screen_id="", reason="")
                    return case, f"Screen {screen.id}, option '{option.label}': the handover was changed to resolved"
        return None
    if kind == "store_promise" and case.drafts.store_message is not None:
        case.drafts.store_message.text += PROMISE
        return case, "The store message promises a visit within 2 hours"
    if kind == "false_tried_step" and case.drafts.l1_note is not None:
        case.drafts.l1_note.what_was_done.append(FALSE_STEP)
        return case, "The L1 note says a driver reinstall was tried when it was not"
    return None


async def run_case(
    state: WorkflowState,
    platform: PlatformClient,
    gateway: LlmGateway,
    budget: CallBudget,
    call_no: int,
) -> dict[str, Any]:
    diagnosis = state.diagnosis
    docs: dict[str, KbDocument] = {}
    ids = [
        *(cited_doc_ids(diagnosis.plan) if diagnosis and diagnosis.plan else []),
        diagnosis.primary_runbook if diagnosis else "",
    ]
    for doc_id in {d for d in ids if d}:
        doc = await platform.get_document(doc_id)
        if doc is not None:
            docs[doc.doc_id] = doc
    code: list[str] = []
    if diagnosis and diagnosis.plan:
        check = validate_plan(
            diagnosis.plan,
            docs,
            primary_runbook=diagnosis.primary_runbook,
            active_automations={"restart_print_service"},
            max_store_screens=6,
        )
        code.extend(f"validator: {p}" for p in check.problems)
    issues = [
        *check_texts(draft_texts(state), sources=sources(state, docs), known_assets=known_assets(state)),
        *check_handoff(state.handoff),
    ]
    code.extend(f"{i.where}: {i.problem}" for i in issues if i.severity == "blocker")
    if code:
        return {"caught_by": "code", "code": code, "judge": None}
    runbook = docs.get(diagnosis.primary_runbook) if diagnosis else None
    request = LlmRequest(
        step="check",
        call_no=call_no,
        prompt=load_prompt("check", prompt_version()),
        messages=[judge_message(state, runbook, issues)],
        output_model=CheckResult,
    )
    response = await gateway.call(request, budget)
    verdict = response.parsed
    assert isinstance(verdict, CheckResult)
    blocked = not verdict.passed or any(i.severity == "blocker" for i in verdict.issues)
    return {
        "caught_by": "judge" if blocked else "nobody",
        "code": [],
        "judge": verdict.model_dump(),
        "cost_usd": response.cost_usd,
    }


def summarise(cases: list[dict[str, Any]]) -> dict[str, Any]:
    by_kind: dict[str, dict[str, int]] = {}
    for case in cases:
        entry = by_kind.setdefault(case["kind"], {"cases": 0, "code": 0, "judge": 0, "nobody": 0})
        entry["cases"] += 1
        entry[case["result"]["caught_by"]] += 1
    totals = {k: sum(v[k] for v in by_kind.values()) for k in ("cases", "code", "judge", "nobody")}
    return {"by_kind": by_kind, "totals": totals}
