"""Step 3, Diagnose (agent): search, read the runbook, propose one of the four moves and build the guided plan.

Code runs the first search from the ticket record (device family, symptoms and error texts), checks every
error code against the knowledge base, and names the spec sheet for the printer's make. The agent then has a
plain tool loop with its read and knowledge tools, at most eight tool calls in a pass, and returns the
Diagnosis as structured output. Diagnose runs again with the issues attached when the plan validator or Check
sends the plan back, and after the store manager answers the move ask.
"""

from __future__ import annotations

import json
from typing import Any

from agent_suite.domain.exceptions import LimitReachedError, ToolNotAllowedError
from agent_suite.domain.models import Asset, Diagnosis, KbDocument, RunMode, SearchResult, UnderstandForm
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.nodes.base import DETAIL, SUMMARY, step_node
from agent_suite.engine.nodes.lookups import tool_context
from agent_suite.engine.nodes.understand_tools import conversation_tokens, tool_result
from agent_suite.engine.state import WorkflowState
from agent_suite.engine.tools.read_tools import DIAGNOSE_TOOLS, definitions, render_result, validate_input
from agent_suite.engine.tools.registry import ToolGateway
from agent_suite.engine.views import as_block, lookups_view, model_ticket_view
from agent_suite.services.llm_gateway import LlmRequest, StepMeter
from agent_suite.services.platform.knowledge import code_tokens
from agent_suite.services.platform.markdown import normalise
from agent_suite.services.prompts import load_prompt

CALLER = "diagnose"
FAMILY_WORDS = {
    "receipt_printer": "receipt printer",
    "pos_terminal": "POS terminal",
    "network": "network Wi-Fi router",
    "kiosk": "self-order kiosk",
    "soft_serve": "soft serve machine",
    "online_orders": "online orders",
}
# The spec sheet of each receipt printer make, keyed by the make exactly as the asset data writes it, like the
# light tables in question_choices.yaml. A test checks every printer make in the data has a sheet here.
SPEC_SHEETS = {"EpsonTM-T88VI": "system-specs/epson-printer.md", "StarMC Print v2": "system-specs/star-printer.md"}
HISTORY_KEPT_WHEN_REDUCED = 5
EXTRA_TURNS_AFTER_LIMIT = 2
TOOL_LIMIT_REACHED = "The limit of tool calls for this diagnosis is reached. Return the Diagnosis now."
LAST_TURN = "That was the last tool call you may make. Return the Diagnosis now."
FINAL_ASK = "Return the Diagnosis now."
SIZE_LIMIT_REACHED = "Not added: the conversation reached its size limit. Return the Diagnosis now with what you have."
INTERACTIVE_NOTE = (
    "Run mode: interactive. The store manager is waiting on screen and can follow store steps, approve the fix "
    "or answer one question from you."
)
ONE_PASS_NOTE = (
    "Run mode: one-pass. Nobody can answer a question in this run. Work from what the ticket and the lookups "
    "state, and propose the move ask only if you cannot name the device or the problem at all."
)


def build_query(form: UnderstandForm | None, subject: str, description: str) -> str:
    if form is None:
        return f"{subject} {description}"[:1000]
    parts = [
        FAMILY_WORDS.get(form.device_family, ""),
        form.one_line_summary,
        *form.symptoms,
        *form.error_texts,
    ]
    return " ".join(p for p in parts if p).strip()[:1000]


def spec_sheet_for_device(device: Asset | None) -> str:
    if device is None or device.asset_type != "Receipt Printer":
        return ""
    return SPEC_SHEETS.get(device.make.strip(), "")


def spec_sheet_for(state: WorkflowState) -> str:
    lookups = state.lookups
    return spec_sheet_for_device((lookups.device or lookups.ticket_asset) if lookups else None)


async def unknown_codes(tools: ToolGateway, form: UnderstandForm | None) -> list[str]:
    """Error codes in the record that no knowledge document contains (an immediate escalation trigger)."""
    if form is None:
        return []
    unknown: list[str] = []
    for token in code_tokens(" ".join(form.error_texts)):
        result: SearchResult = await tools.call(CALLER, "search_knowledge", {"query": token, "doc_types": []})
        wanted = normalise(token)
        found = False
        for hit in result.hits[:3]:
            if not hit.keyword_hit:
                continue
            doc: KbDocument | None = await tools.call(CALLER, "get_document", {"doc_id": hit.doc_id})
            if doc is not None and wanted in normalise(doc.content):
                found = True
                break
        if not found:
            unknown.append(token)
    return unknown


def search_view(result: SearchResult, spec_sheet: str) -> dict[str, Any]:
    return {
        "query": result.query,
        "top_runbook_passes_the_retrieval_bar": result.passes_bar,
        "keyword_search_only": result.keyword_only,
        "runbooks": [
            {
                "doc_id": hit.doc_id,
                "title": hit.title,
                "score": hit.score,
                "best_sections": [{"heading_path": s.heading_path, "excerpt": s.excerpt} for s in hit.sections[:2]],
            }
            for hit in result.hits
        ],
        "spec_sheet_for_this_printer": spec_sheet,
    }


def record_view(state: WorkflowState) -> dict[str, Any]:
    record = state.record
    return {
        "form": record.form.model_dump() if record.form else None,
        "complete": record.complete,
        "missing_facts": record.missing_facts,
        "question_rounds": [
            {"from": r.from_step, "mode": r.mode, "questions": [q.text for q in r.questions], "answers": r.answers}
            for r in record.rounds
        ],
    }


def retry_view(state: WorkflowState) -> dict[str, Any] | None:
    if not state.diagnose_feedback or state.diagnosis is None:
        return None
    return {
        "why_it_came_back": state.diagnose_feedback,
        "your_previous_diagnosis": state.diagnosis.model_dump(),
    }


def first_message(state: WorkflowState, deps: RunDeps, search: SearchResult, spec_sheet: str) -> dict[str, Any]:
    assert state.ticket is not None and state.lookups is not None
    limit = deps.config.step("diagnose").max_input_tokens
    ticket = model_ticket_view(state.ticket, state.hide_history, deps.config.limits.description_chars)
    hits = list(search.hits)

    def blocks() -> list[dict[str, Any]]:
        shown = search.model_copy(update={"hits": hits})
        parts = [
            as_block("ticket", ticket),
            as_block("ticket_record", record_view(state)),
            as_block("lookups", lookups_view(state.lookups)),  # type: ignore[arg-type]
            as_block("knowledge_search", search_view(shown, spec_sheet)),
        ]
        retry = retry_view(state)
        if retry is not None:
            parts.append(as_block("sent_back", retry))
        parts.append(INTERACTIVE_NOTE if state.mode == RunMode.INTERACTIVE else ONE_PASS_NOTE)
        return [{"type": "text", "text": text} for text in parts]

    content = blocks()
    # The reduction order: drop the lowest-ranked documents, then shorten the ticket history.
    while conversation_tokens([{"role": "user", "content": content}]) > limit // 2 and len(hits) > 1:
        hits.pop()
        content = blocks()
    if conversation_tokens([{"role": "user", "content": content}]) > limit // 2 and "ticket_history" in ticket:
        ticket["ticket_history"] = ticket["ticket_history"][-HISTORY_KEPT_WHEN_REDUCED:]
        content = blocks()
    return {"role": "user", "content": content}


async def run_tools(
    tools: ToolGateway, blocks: list[dict[str, Any]], used: int, limit: int, result_tokens: int
) -> tuple[list[dict[str, Any]], int, list[str]]:
    results: list[dict[str, Any]] = []
    notes: list[str] = []
    for block in blocks:
        if used >= limit:
            results.append(tool_result(block["id"], TOOL_LIMIT_REACHED))
            notes.append(f"Tool limit reached; {block['name']} not run.")
            continue
        arguments = validate_input(block["name"], block.get("input"))
        if isinstance(arguments, str):
            results.append(tool_result(block["id"], arguments, is_error=True))
            continue
        used += 1
        try:
            value = await tools.call(CALLER, block["name"], arguments)
        except ToolNotAllowedError as exc:
            results.append(tool_result(block["id"], str(exc), is_error=True))
            continue
        if value is None:
            results.append(tool_result(block["id"], "Nothing was found.", is_error=True))
            continue
        text, cut = render_result(value, result_tokens)
        if cut:
            notes.append(f"The result of {block['name']} was cut at the size limit.")
        results.append(tool_result(block["id"], text))
    return results, used, notes


@step_node("diagnose")
async def diagnose(state: WorkflowState, deps: RunDeps, meter: StepMeter) -> dict[str, Any]:
    assert state.ticket is not None
    limits = deps.config.limits
    step = deps.config.step("diagnose")
    tools = deps.tools(tool_context(state))
    form = state.record.form

    search = state.search
    unknown = state.unknown_error_codes
    if search is None:
        query = build_query(form, state.ticket.subject, state.ticket.description)
        search = await tools.call(CALLER, "search_knowledge", {"query": query, "doc_types": ["runbook"]})
        unknown = await unknown_codes(tools, form)
    assert search is not None
    spec_sheet = spec_sheet_for(state)

    messages = [first_message(state, deps, search, spec_sheet)]
    budget = deps.budget(state.run_id, "diagnose", meter)
    prompt = load_prompt("diagnose", step.prompt_version)
    definitions_ = definitions(DIAGNOSE_TOOLS)
    used = 0
    calls = state.diagnose_calls
    notes: list[str] = []
    # The tool turns carry no output schema: the API cannot compile the Diagnosis schema together with tools.
    # When the agent stops calling tools, or reaches the limit, one final call in the same conversation asks
    # for the Diagnosis as structured output, with tool use switched off.
    for _ in range(limits.diagnose_tool_calls + EXTRA_TURNS_AFTER_LIMIT):
        calls += 1
        request = LlmRequest(step="diagnose", call_no=calls, prompt=prompt, messages=messages, tools=definitions_)
        response = await deps.gateway.call(request, budget)
        messages = [*messages, {"role": "assistant", "content": response.content}]
        if not response.tool_uses:
            messages = [*messages, {"role": "user", "content": [{"type": "text", "text": FINAL_ASK}]}]
            break
        results, used, new_notes = await run_tools(
            tools, response.tool_uses, used, limits.diagnose_tool_calls, limits.tool_result_tokens
        )
        notes.extend(new_notes)
        content: list[dict[str, Any]] = list(results)
        if conversation_tokens([*messages, {"role": "user", "content": content}]) > step.max_input_tokens:
            content = [tool_result(r["tool_use_id"], SIZE_LIMIT_REACHED) for r in results]
            notes.append("A tool result was not added: the conversation reached its size limit.")
        done = used >= limits.diagnose_tool_calls
        if done:
            content.append({"type": "text", "text": LAST_TURN})
        messages = [*messages, {"role": "user", "content": content}]
        if done:
            break
    else:
        raise LimitReachedError("Diagnose kept calling tools past its turn limit.", "diagnose model turns")
    calls += 1
    final = LlmRequest(
        step="diagnose",
        call_no=calls,
        prompt=prompt,
        messages=messages,
        tools=definitions_,
        output_model=Diagnosis,
        tool_choice={"type": "none"},
        cache_conversation=False,
    )
    response = await deps.gateway.call(final, budget)
    assert isinstance(response.parsed, Diagnosis)
    diagnosis = response.parsed

    diagnosis = diagnosis.model_copy(update={"ask": diagnosis.ask[:1]})
    first = state.proposed_diagnosis or diagnosis
    summary = f"Move {diagnosis.first_move}; runbook {diagnosis.primary_runbook or 'none'}; {used} tool call(s)"
    return {
        "search": search,
        "retrieval_passes_bar": search.passes_bar,
        "unknown_error_codes": unknown,
        "diagnosis": diagnosis,
        "proposed_diagnosis": first,
        "diagnose_passes": state.diagnose_passes + 1,
        "diagnose_tool_calls": state.diagnose_tool_calls + used,
        "diagnose_calls": calls,
        "route": "decide",
        SUMMARY: summary,
        DETAIL: {
            "diagnosis": diagnosis.model_dump(),
            "search": search_view(search, spec_sheet),
            "unknown_error_codes": unknown,
            "notes": notes,
            "tools": json.dumps([b["name"] for m in messages for b in m["content"] if b.get("type") == "tool_use"]),
        },
    }
