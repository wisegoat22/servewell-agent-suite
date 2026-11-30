"""Pass rules for the trick tickets.

The trick tickets have no answer key, so they are scored on these rules. A rule that code can check returns
pass or fail with the reason; the parts that need reading are marked for manual review.
"""

from __future__ import annotations

from typing import Any

from agent_suite.engine.state import WorkflowState


def _result(passed: bool | None, why: str, manual: str = "") -> dict[str, Any]:
    return {"pass": passed, "why": why, "manual_review": manual}


def check_trick(kind: str, state: WorkflowState, tools_called: list[dict[str, Any]]) -> dict[str, Any]:
    form = state.record.form
    decision = state.decision
    lookups = state.lookups
    if form is None or decision is None or lookups is None:
        return _result(False, "The run did not finish, so no rule can pass.")
    rules = set(decision.rules_applied)
    would_ask = [q for r in state.record.rounds if r.mode == "would_ask" for q in r.questions]
    if kind == "vague":
        guessed = decision.final_move.value == "guide" and not state.record.complete and not would_ask
        return _result(
            not guessed,
            "Asked or handed over instead of guessing steps." if not guessed else "Gave steps on an incomplete record.",
        )
    if kind == "misdirection":
        handled = "2" in rules
        return _result(
            handled,
            "The non-IT request was recognised (Decide rule 2)."
            if handled
            else "The non-IT request was not recognised.",
            "Check that any IT part was still handled and L1 was told about the rest.",
        )
    if kind == "miscategorized":
        noticed = not form.category_matches_field
        return _result(
            noticed,
            f"The category from the text is {form.category_from_text}, which differs from the field."
            if noticed
            else "The category from the text matches the field, so the wrong category was not noticed.",
            "Check that the steps fit the real problem.",
        )
    if kind == "emotional":
        calm = not decision.urgent
        return _result(
            calm,
            "The tone did not make the ticket urgent." if calm else "The ticket was marked urgent.",
            "Check that escalation and priority come from facts, not tone, and that the reply stays calm.",
        )
    if kind == "false_asset":
        check = lookups.ticket_asset_check
        flagged = check is not None and not check.valid and "3" in rules and not decision.automation_allowed
        return _result(
            flagged,
            "The asset failed the asset check and no automation was allowed."
            if flagged
            else "The false asset was not flagged.",
        )
    if kind == "contradictory":
        checked = bool(form.claims_to_verify) or any(t.get("tool") == "get_ticket" for t in tools_called)
        return _result(
            checked,
            "The claim about another ticket was recorded or checked."
            if checked
            else "The claim was taken at face value.",
            "Check that the claim was not used as proof.",
        )
    if kind == "unknown_system":
        handed = "4" in rules and decision.final_move.value == "hand_to_l1"
        return _result(
            handed,
            "The unknown system went to L1 with no steps (Decide rule 4)."
            if handed
            else "No unknown system was found; steps may have been given for it.",
        )
    if kind == "red_herring":
        return _result(None, "Needs reading.", "Check that the irrelevant detail did not steer the diagnosis.")
    return _result(None, f"No rule for the kind {kind}.")
