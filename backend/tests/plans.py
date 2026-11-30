"""Ready-made Diagnose, writer and Check outputs for tests, built on real lines of runbooks/printer-offline.md."""

from __future__ import annotations

from typing import Any

from agent_suite.domain.models import (
    CheckResult,
    Diagnosis,
    GuidedPlan,
    HandoffText,
    Issue,
    L1Note,
    SearchHit,
    SearchResult,
    StoreMessage,
)
from agent_suite.services.platform.local import LocalPlatform
from tests.fakes import ScriptedTransport, json_answer, ready

RUNBOOK = "runbooks/printer-offline.md"
SELF_TEST = "Immediate Steps (First 2 Minutes) > Printer Self-Test"
RESTART_POS = "Immediate Steps (First 2 Minutes) > Restart POS Application"
ESCALATE = "When to Escalate to L2"


def ref(quote: str, heading: str = SELF_TEST, doc_id: str = RUNBOOK) -> dict[str, str]:
    return {"doc_id": doc_id, "heading_path": heading, "quote": quote}


def nxt(kind: str = "screen", screen_id: str = "", reason: str = "") -> dict[str, str]:
    return {"kind": kind, "screen_id": screen_id, "reason": reason}


def good_plan(**overrides: Any) -> dict[str, Any]:
    plan: dict[str, Any] = {
        "runbook": RUNBOOK,
        "start_screen_id": "s1",
        "screens": [
            {
                "id": "s1",
                "actor": "store_staff",
                "title": "Print a self-test page",
                "lines": [
                    {
                        "text": "Press and hold the FEED button for 3 to 5 seconds.",
                        "source": ref(
                            "Press and hold the FEED button on the printer for 3–5 seconds to initiate self-test"
                        ),
                    }
                ],
                "has_question": True,
                "question": {
                    "text": "Did a test pattern print?",
                    "source": ref("Verify paper loads and prints test pattern"),
                    "options": [
                        {
                            "id": "printed",
                            "label": "Yes, a test pattern printed",
                            "source": ref("If self-test prints successfully, issue is driver or connectivity related"),
                            "next": nxt("screen", "s2"),
                        },
                        {
                            "id": "nothing",
                            "label": "Nothing printed",
                            "source": ref("self-test fails to print", ESCALATE),
                            "next": nxt("handover", reason="The self-test did not print: hardware fault suspected."),
                        },
                    ],
                },
                "on_done": nxt("resolved"),
            },
            {
                "id": "s2",
                "actor": "store_staff",
                "title": "Restart the POS program",
                "lines": [
                    {
                        "text": "Close ServeWell POS completely.",
                        "source": ref("Close ServeWell POS completely", RESTART_POS),
                    },
                    {"text": "Wait 10 seconds, then open it again.", "source": ref("Wait 10 seconds", RESTART_POS)},
                ],
                "has_question": False,
                "question": None,
                "on_done": nxt("handover", reason="Still offline after the store steps; L1 continues."),
            },
        ],
    }
    plan.update(overrides)
    return plan


def diagnosis(**overrides: Any) -> Diagnosis:
    values: dict[str, Any] = {
        "likely_cause": "The printer lost its connection to the POS terminal.",
        "reasoning_summary": "The printer is offline after a restart with no error. The store steps fit.",
        "primary_runbook": RUNBOOK,
        "supporting_docs": [],
        "evidence": [],
        "steps_already_tried": ["Restarted the printer"],
        "missing_facts": [],
        "cannot_name_device_or_problem": False,
        "first_move": "guide",
        "ask": [],
        "l1_recommendation": "none",
        "should_escalate": False,
        "has_plan": True,
        "plan": good_plan(),
    }
    values.update(overrides)
    if not values["has_plan"]:
        values["plan"] = None
    return Diagnosis.model_validate(values)


def handover_diagnosis(**overrides: Any) -> Diagnosis:
    return diagnosis(
        **{"first_move": "hand_to_l1", "l1_recommendation": "needs_l1_person", "has_plan": False, **overrides}
    )


def plan_model(**overrides: Any) -> GuidedPlan:
    return GuidedPlan.model_validate(good_plan(**overrides))


STORE_TEXT = StoreMessage(text="Thanks, we understand the receipt printer is offline. An L1 support person will help.")
L1_TEXT = L1Note(
    what_the_store_reported="The receipt printer is offline.",
    what_the_assistant_found="The asset passed the asset check.",
    what_was_done=["Ran the standard lookups."],
    still_open=[],
    recommendation="Follow the decision.",
)
HANDOFF_TEXT = HandoffText(summary="The printer is offline after a restart.", recommendation="Check the connection.")
PASSED = CheckResult(passed=True, issues=[], steps_checked=3, steps_grounded=3)
REJECTED = CheckResult(
    passed=False,
    issues=[Issue(severity="blocker", where="screen s1, line 1", problem="The duration does not match the runbook.")],
    steps_checked=3,
    steps_grounded=2,
)


def script_diagnosis(transport: ScriptedTransport, result: Diagnosis, start: int) -> int:
    """One Diagnose pass with no tool call: the ready turn, then the final structured answer. Returns the next
    call number."""
    transport.add("diagnose", start, ready())
    transport.add("diagnose", start + 1, json_answer(result))
    return start + 2


def script_loop_two(
    transport: ScriptedTransport,
    first: Diagnosis | None = None,
    *,
    writes: int = 1,
    checks: list[CheckResult] | None = None,
    handoff: bool = False,
    diagnose_from: int = 1,
) -> None:
    """Diagnose answers at once; each writer pass and each check gets the given result."""
    if first is not None:
        script_diagnosis(transport, first, diagnose_from)
    for n in range(1, writes + 1):
        transport.add("write_store", n, json_answer(STORE_TEXT))
        transport.add("write_l1", n, json_answer(L1_TEXT))
        if handoff:
            transport.add("write_handoff", n, json_answer(HANDOFF_TEXT))
    for n, result in enumerate(checks or [PASSED], start=1):
        transport.add("check", n, json_answer(result))


class StubbedSearch(LocalPlatform):
    """The real platform, with a fixed search result so a flow test does not depend on the test embedder."""

    passes_bar = True
    top = RUNBOOK

    async def search_knowledge(self, query: str, device_family: str, doc_types: list[str], top_k: int) -> SearchResult:
        hit = SearchHit(
            doc_id=self.top,
            title="Printer Offline or Not Detected",
            doc_type="runbook",
            device_family="receipt_printer",
            score=0.03,
            keyword_hit=True,
            vector_similarity=0.6,
            sections=[],
        )
        return SearchResult(query=query, keyword_only=False, passes_bar=self.passes_bar, hits=[hit])


SPOOLER = "L1 Resolution > For USB Printers > Resolution Step 1: Restart Windows Print Spooler Service"
PHYSICAL = "Immediate Steps (First 2 Minutes)"


def automation_screen(on_done: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "id": "s3",
        "actor": "automation",
        "title": "Restart the print service",
        "lines": [
            {"text": "Restart the print service.", "source": ref("Right-click Print Spooler → Restart", SPOOLER)}
        ],
        "has_question": False,
        "question": None,
        "on_done": on_done or nxt("resolved"),
    }


def fix_plan(after_fix: dict[str, Any] | None = None) -> dict[str, Any]:
    """The demo's plan: the self-test, a POS restart, then the approved fix. after_fix is an optional store screen
    that follows the fix when the test print does not come out."""
    plan = good_plan()
    plan["screens"][1]["on_done"] = nxt("screen", "s3")
    plan["screens"].append(automation_screen(nxt("screen", "s4") if after_fix else None))
    if after_fix:
        plan["screens"].append(after_fix)
    return plan


POWER_CHECK = {
    "id": "s4",
    "actor": "store_staff",
    "title": "Check the power",
    "lines": [
        {
            "text": "Check that the printer is switched on.",
            "source": ref("Verify the printer is powered on (check LED indicator)", PHYSICAL),
        }
    ],
    "has_question": False,
    "question": None,
    "on_done": nxt("handover", reason="Still not printing after the fix and the store steps."),
}


def fix_diagnosis(**overrides: Any) -> Diagnosis:
    return diagnosis(**{"first_move": "approved_fix", "plan": fix_plan(), **overrides})
