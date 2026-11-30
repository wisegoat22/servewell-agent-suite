"""The code and the prompts find their way in a runbook by the names of its sections. A renamed section would take
the store's steps or L1's steps away without any error, so these tests read every runbook in the data."""

from __future__ import annotations

from pathlib import Path

from agent_suite.config import get_settings
from agent_suite.engine.guardrails.plan_validator import (
    AUTOMATION_STEPS,
    L1_RUNBOOK_SECTIONS,
    STORE_RUNBOOK_SECTIONS,
)
from agent_suite.engine.guardrails.scope import TESTED_FAMILY
from agent_suite.services.platform.knowledge import device_family_for
from agent_suite.services.platform.markdown import (
    PATH_SEPARATOR,
    ParsedDoc,
    normalise,
    normalise_path,
    parse,
    section_text,
)

ESCALATION_SECTION = "When to Escalate to L2"


def runbooks() -> dict[str, ParsedDoc]:
    root = get_settings().pack_dir / "kb"
    return {
        path.relative_to(root).as_posix(): parse(path.read_text(encoding="utf-8"))
        for path in sorted((root / "runbooks").glob("*.md"))
    }


def top_sections(doc: ParsedDoc) -> dict[str, str]:
    """The top headings as the plan validator reads them, each with its text."""
    names = {normalise_path(s.heading_path).split(PATH_SEPARATOR, 1)[0] for s in doc.sections if s.heading_path}
    return {name: section_text(doc, name) or "" for name in names}


def test_every_runbook_has_the_sections_the_plan_validator_reads() -> None:
    books = runbooks()
    assert books, "the data has no runbooks"
    for doc_id, doc in books.items():
        sections = top_sections(doc)
        for wanted in (*STORE_RUNBOOK_SECTIONS, *L1_RUNBOOK_SECTIONS):
            text = next((text for name, text in sections.items() if name.startswith(wanted)), "")
            assert text.strip(), f"{doc_id} has no '{wanted}' section with text in it"


def test_every_runbook_in_the_tested_scope_says_when_to_escalate() -> None:
    """Diagnose and the judge are told to read this section by its name."""
    printers = {
        doc_id: doc for doc_id, doc in runbooks().items() if device_family_for(Path(doc_id), "runbook") == TESTED_FAMILY
    }
    assert printers, "the data has no printer runbooks"
    for doc_id, doc in printers.items():
        assert (section_text(doc, ESCALATION_SECTION) or "").strip(), f"{doc_id} has no '{ESCALATION_SECTION}' section"


def test_the_step_each_automation_stands_for_is_still_in_its_runbook() -> None:
    books = runbooks()
    for automation, (doc_id, phrase) in AUTOMATION_STEPS.items():
        headings = [normalise_path(s.heading_path) for s in books[doc_id].sections]
        assert any(phrase in normalise(h) and h.startswith(L1_RUNBOOK_SECTIONS) for h in headings), automation
