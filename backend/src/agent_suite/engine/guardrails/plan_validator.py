"""The plan validator: free code checks on a GuidedPlan, run after Decide and before Write.

1. Every quote in a SourceRef is found in the named document under the named heading.
2. A store screen cites only store sections (in a runbook, Immediate Steps); an L1 screen cites L1 Diagnosis
   Steps or L1 Resolution.
3. An automation screen is allowed only for an automation in the policy table and cites the step it automates.
4. Every next reference points to a screen that exists or to an end, every path ends, and there are no loops.
5. A question has the runbook's own outcomes as options; the interface adds "something else" by itself.
6. Steps already tried are left out or marked: that is a question of meaning, so the Check judge tests it.
7. A store manager sees at most six screens.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from agent_suite.domain.models import GuidedPlan, KbDocument, NextRef, Screen, SourceRef
from agent_suite.services.platform.markdown import (
    PATH_SEPARATOR,
    ParsedDoc,
    normalise,
    normalise_path,
    parse,
    quote_in_section,
    section_text,
)

STORE_RUNBOOK_SECTIONS = ("immediate steps",)
L1_RUNBOOK_SECTIONS = ("l1 diagnosis steps", "l1 resolution")
STORE_DOC_TYPES = {"runbook", "faq"}
# The runbook step each automation in the policy table automates: document and a phrase of its heading.
AUTOMATION_STEPS: dict[str, tuple[str, str]] = {
    "restart_print_service": ("runbooks/printer-offline.md", "print spooler"),
}
ADDED_BY_INTERFACE = {"something else", "other", "none of these", "i am not sure", "not sure", "i need a person"}


@dataclass
class PlanCheck:
    valid: bool
    problems: list[str] = field(default_factory=list)
    refs_checked: int = 0
    refs_grounded: int = 0
    store_screens: int = 0
    doc_ids: list[str] = field(default_factory=list)


@dataclass
class _Docs:
    by_id: dict[str, KbDocument]
    parsed: dict[str, ParsedDoc] = field(default_factory=dict)

    def resolve(self, doc_id: str) -> str | None:
        """The known doc_id for what the model wrote; a bare file name is accepted when it is unique."""
        if doc_id in self.by_id:
            return doc_id
        matches = [known for known in self.by_id if known.endswith("/" + doc_id.lstrip("/"))]
        return matches[0] if len(matches) == 1 else None

    def get(self, doc_id: str) -> tuple[KbDocument, ParsedDoc] | None:
        known = self.resolve(doc_id)
        if known is None:
            return None
        if known not in self.parsed:
            self.parsed[known] = parse(self.by_id[known].content)
        return self.by_id[known], self.parsed[known]


def resolve_heading(parsed: ParsedDoc, heading_path: str) -> str:
    """The heading path as the document has it. A leading document title is dropped, and a sub-heading that the
    document does not mark as a heading (such as a numbered bold step label) falls back to its nearest parent
    heading, under which the quote must still be found."""
    parts = [p for p in heading_path.split(PATH_SEPARATOR.strip()) if p.strip()]
    parts = [p.strip() for p in parts]
    if len(parts) > 1 and normalise(parts[0]) == normalise(parsed.title):
        parts = parts[1:]
    while parts:
        candidate = PATH_SEPARATOR.join(parts)
        if section_text(parsed, candidate) is not None:
            return candidate
        parts = parts[:-1]
    return heading_path


def ref_found(docs: _Docs, ref: SourceRef) -> bool:
    found = docs.get(ref.doc_id)
    if found is None:
        return False
    _, parsed = found
    return quote_in_section(parsed, resolve_heading(parsed, ref.heading_path), ref.quote)


def _top(ref: SourceRef, parsed: ParsedDoc) -> str:
    return normalise_path(resolve_heading(parsed, ref.heading_path)).split(PATH_SEPARATOR, 1)[0]


def actor_allows(docs: _Docs, actor: str, ref: SourceRef) -> bool:
    found = docs.get(ref.doc_id)
    if found is None:
        return False
    doc, parsed = found
    top = _top(ref, parsed)
    if actor == "store_staff":
        if doc.doc_type == "runbook":
            return top.startswith(STORE_RUNBOOK_SECTIONS)
        return doc.doc_type in STORE_DOC_TYPES
    if doc.doc_type == "runbook":
        return top.startswith(L1_RUNBOOK_SECTIONS)
    return True


def automates_known_step(docs: _Docs, screen: Screen) -> bool:
    for doc_id, phrase in AUTOMATION_STEPS.values():
        for line in screen.lines:
            if docs.resolve(line.source.doc_id) == doc_id and phrase in normalise(line.source.heading_path):
                return True
    return False


def _next_problems(ref: NextRef, where: str, ids: set[str]) -> list[str]:
    if ref.kind == "screen" and ref.screen_id not in ids:
        return [f"{where} points to screen '{ref.screen_id}', which does not exist."]
    if ref.kind == "handover" and not ref.reason.strip():
        return [f"{where} hands over without a reason."]
    return []


def _edges(screen: Screen) -> list[NextRef]:
    if screen.has_question and screen.question is not None:
        return [option.next for option in screen.question.options]
    return [screen.on_done]


def _graph_problems(plan: GuidedPlan) -> list[str]:
    screens = {s.id: s for s in plan.screens}
    problems: list[str] = []
    state: dict[str, str] = {}

    def visit(screen_id: str, trail: list[str]) -> None:
        if state.get(screen_id) == "done":
            return
        if state.get(screen_id) == "open":
            problems.append(f"The plan loops: {' -> '.join([*trail, screen_id])}.")
            return
        state[screen_id] = "open"
        for ref in _edges(screens[screen_id]):
            if ref.kind == "screen" and ref.screen_id in screens:
                visit(ref.screen_id, [*trail, screen_id])
        state[screen_id] = "done"

    if plan.start_screen_id in screens:
        visit(plan.start_screen_id, [])
    return problems


def validate_plan(
    plan: GuidedPlan,
    documents: dict[str, KbDocument],
    *,
    primary_runbook: str,
    active_automations: set[str],
    max_store_screens: int,
) -> PlanCheck:
    docs = _Docs(documents)
    problems: list[str] = []
    ids = [s.id for s in plan.screens]
    id_set = set(ids)
    if len(id_set) != len(ids):
        problems.append("Two screens share an id.")
    if not plan.screens:
        problems.append("The plan has no screens.")
    if plan.start_screen_id not in id_set:
        problems.append(f"The start screen '{plan.start_screen_id}' does not exist.")
    runbook = docs.resolve(plan.runbook)
    if runbook is None:
        problems.append(f"The plan's runbook '{plan.runbook}' is not in the knowledge base.")
    elif docs.resolve(primary_runbook) != runbook:
        problems.append("The plan's runbook is not the Diagnosis's primary runbook.")

    checked = grounded = 0
    for screen in plan.screens:
        where = f"Screen '{screen.id}'"
        refs: list[tuple[str, SourceRef, bool]] = [
            (f"{where}, line {n}", ln.source, True) for n, ln in enumerate(screen.lines, start=1)
        ]
        if not screen.lines:
            problems.append(f"{where} has no lines.")
        if screen.has_question != (screen.question is not None):
            problems.append(f"{where}: has_question does not match whether a question is given.")
        if screen.question is not None:
            refs.append((f"{where}, question", screen.question.source, True))
            options = screen.question.options
            if len(options) < 2:
                problems.append(f"{where}: a question needs at least two of the runbook's outcomes as options.")
            for option in options:
                refs.append((f"{where}, option '{option.id}'", option.source, False))
                if normalise(option.label) in ADDED_BY_INTERFACE:
                    problems.append(f"{where}: the option '{option.label}' is added by the interface itself.")
                problems.extend(_next_problems(option.next, f"{where}, option '{option.id}'", id_set))
        else:
            problems.extend(_next_problems(screen.on_done, where, id_set))
        for label, ref, actor_rule in refs:
            checked += 1
            if not ref_found(docs, ref):
                problems.append(f"{label}: the quote is not in {ref.doc_id} under '{ref.heading_path}'.")
                continue
            grounded += 1
            if actor_rule and not actor_allows(docs, screen.actor, ref):
                problems.append(f"{label}: a {screen.actor} screen may not cite '{ref.heading_path}'.")
        if screen.actor == "automation":
            if not active_automations & set(AUTOMATION_STEPS):
                problems.append(f"{where}: no automation in the policy table is active for this device.")
            elif not automates_known_step(docs, screen):
                problems.append(f"{where}: an automation screen must cite the runbook step it automates.")

    store_screens = sum(1 for s in plan.screens if s.actor == "store_staff")
    if store_screens > max_store_screens:
        problems.append(f"The plan shows {store_screens} screens to the store; the limit is {max_store_screens}.")
    if not any(p.startswith("The start screen") for p in problems):
        problems.extend(_graph_problems(plan))
    cited = sorted({docs.resolve(r) or r for r in _cited_doc_ids(plan)})
    return PlanCheck(
        valid=not problems,
        problems=problems,
        refs_checked=checked,
        refs_grounded=grounded,
        store_screens=store_screens,
        doc_ids=cited,
    )


def _cited_doc_ids(plan: GuidedPlan) -> list[str]:
    ids = [plan.runbook]
    for screen in plan.screens:
        ids.extend(line.source.doc_id for line in screen.lines)
        if screen.question is not None:
            ids.append(screen.question.source.doc_id)
            ids.extend(option.source.doc_id for option in screen.question.options)
    return ids


def cited_doc_ids(plan: GuidedPlan) -> list[str]:
    """Every document the plan cites, as the model wrote the ids (the node fetches them before validating)."""
    return sorted(set(_cited_doc_ids(plan)))
