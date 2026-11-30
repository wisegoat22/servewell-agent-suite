"""The checks summary L1 reads: the retrieval line names the best match and the runbook in use."""

from __future__ import annotations

from agent_suite.domain.models import SearchHit, SearchResult
from agent_suite.engine.checks_summary import retrieval_line
from agent_suite.engine.state import WorkflowState
from tests.plans import RUNBOOK, diagnosis

PAPER_JAM = "runbooks/printer-paper-jam.md"


def state_with(*matches: str, used: str = RUNBOOK, passes: bool = True) -> WorkflowState:
    hits = [
        SearchHit(
            doc_id=doc_id,
            title=doc_id,
            doc_type="runbook",
            device_family="receipt_printer",
            score=0.03,
            keyword_hit=True,
            vector_similarity=0.6,
            sections=[],
        )
        for doc_id in matches
    ]
    return WorkflowState(
        run_id="RUN-1",
        ticket_id="INC-1",
        search=SearchResult(query="printer", keyword_only=False, passes_bar=passes, hits=hits),
        retrieval_passes_bar=passes,
        diagnosis=diagnosis(primary_runbook=used) if used else None,
    )


def result(state: WorkflowState) -> str:
    line = retrieval_line(state)
    assert line is not None
    return line.result


def test_the_runbook_in_use_is_named_with_its_place_when_it_is_not_the_best_match() -> None:
    assert result(state_with(PAPER_JAM, RUNBOOK)) == (
        f"passed; best match {PAPER_JAM}; the diagnosis uses {RUNBOOK} (match 2 of 2)"
    )
    assert result(state_with(PAPER_JAM)) == (
        f"passed; best match {PAPER_JAM}; the diagnosis uses {RUNBOOK} (not among the matches of the first search)"
    )


def test_a_best_match_in_use_is_named_once_and_a_bare_file_name_is_understood() -> None:
    assert result(state_with(RUNBOOK, PAPER_JAM)) == f"passed; best match {RUNBOOK}"
    assert result(state_with(RUNBOOK, used="printer-offline.md")) == f"passed; best match {RUNBOOK}"


def test_no_search_no_line_and_a_failed_bar_says_so() -> None:
    assert retrieval_line(WorkflowState(run_id="RUN-1", ticket_id="INC-1")) is None
    assert result(state_with(PAPER_JAM, used="", passes=False)) == f"not passed; best match {PAPER_JAM}"
    assert result(state_with(used="", passes=False)) == "not passed; best match none"
