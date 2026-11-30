"""The tools the two agents may call, as Claude sees them, with strict schemas and input validation.

Each definition maps to a platform function through the ToolGateway, which checks the permission map and
records the call. Results are cut at a section break when they pass the tool-result size limit.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from agent_suite.domain.models import KbDocument, Store
from agent_suite.engine.views import model_store_view
from agent_suite.services.llm_gateway import CHARS_PER_TOKEN


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TicketIdInput(_Strict):
    ticket_id: str


class RelatedInput(_Strict):
    asset_id: str
    days: int


class NoInput(_Strict):
    pass


class AssetIdInput(_Strict):
    asset_id: str


class SlaInput(_Strict):
    priority: Literal["P1", "P2", "P3", "P4"]
    category: str


class KnownIssuesInput(_Strict):
    system: str
    version: str


class SearchInput(_Strict):
    query: str
    doc_types: list[Literal["runbook", "faq", "sop", "spec"]]


class DocumentInput(_Strict):
    doc_id: str


INPUT_MODELS: dict[str, type[BaseModel]] = {
    "get_ticket": TicketIdInput,
    "find_related_tickets": RelatedInput,
    "get_store": NoInput,
    "get_asset": AssetIdInput,
    "list_store_assets": NoInput,
    "get_sla": SlaInput,
    "get_known_issues": KnownIssuesInput,
    "get_device_status": AssetIdInput,
    "search_knowledge": SearchInput,
    "get_document": DocumentInput,
}

DESCRIPTIONS: dict[str, str] = {
    "get_ticket": "Read a ticket by id. Call it to check a claim about an earlier ticket, for example that "
    "another ticket fixed this problem before. Another store's ticket only shows that it exists.",
    "find_related_tickets": "List earlier tickets of this store for one asset in the last N days. Call it when "
    "you need the device's recent history beyond what the lookups already show.",
    "get_store": "Read this ticket's store: name, city and type (corporate or franchise).",
    "get_asset": "Read one asset by id. Call it when the ticket mentions an asset id that the lookups did not "
    "check. Another store's asset only shows that it exists and belongs elsewhere.",
    "list_store_assets": "List every device of this ticket's store with type, make, model and version.",
    "get_sla": "Read the SLA targets for a priority and a category.",
    "get_known_issues": "Read known issues for a system and version, from the version matrix. Call it when the "
    "ticket names a system version that the lookups did not cover.",
    "get_device_status": "Read the current device status of an asset of this store, when a reading exists.",
    "search_knowledge": "Search the runbooks, FAQs, SOPs and spec sheets by words and by meaning. Returns ranked "
    "documents with their best sections, and whether the top document passes the retrieval bar. Code has already "
    "searched the runbooks with the ticket record, so search again only when those results do not fit the problem. "
    "Write the query as the problem in a few plain words: what goes wrong, the exact error text and what the device "
    "status shows. Search for the problem, not the device.",
    "get_document": "Read a whole document by doc_id, for example runbooks/printer-offline.md. Read the runbook "
    "you base a plan on in full, because its escalation conditions are at the end.",
}

UNDERSTAND_READ_TOOLS = (
    "get_ticket",
    "find_related_tickets",
    "get_store",
    "get_asset",
    "list_store_assets",
    "get_sla",
    "get_known_issues",
    "get_device_status",
)
DIAGNOSE_TOOLS = (
    "search_knowledge",
    "get_document",
    "get_ticket",
    "find_related_tickets",
    "get_known_issues",
    "get_device_status",
)


def _schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    schema.pop("title", None)
    for prop in schema.get("properties", {}).values():
        prop.pop("title", None)
    schema["additionalProperties"] = False
    schema.setdefault("required", [])
    schema.setdefault("properties", {})
    return schema


def tool_definition(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "description": DESCRIPTIONS[name],
        "input_schema": _schema(INPUT_MODELS[name]),
        "strict": True,
    }


def definitions(names: tuple[str, ...]) -> list[dict[str, Any]]:
    return [tool_definition(name) for name in names]


def validate_input(name: str, raw: Any) -> dict[str, Any] | str:
    """The validated arguments, or a plain-words error for an is_error tool result."""
    model = INPUT_MODELS.get(name)
    if model is None:
        return f"There is no tool named {name}."
    try:
        return model.model_validate(raw).model_dump()
    except ValidationError as exc:
        return (
            f"The input for {name} is not valid: {exc.error_count()} problem(s). " + json.dumps(raw, default=str)[:300]
        )


def render_result(result: Any, max_tokens: int) -> tuple[str, bool]:
    """JSON for the model, cut at a section break when it passes the size limit. Returns the text and whether
    it was cut."""
    if isinstance(result, KbDocument):
        text = f"doc_id: {result.doc_id}\ntitle: {result.title}\ntype: {result.doc_type}\n\n{result.content}"
    elif isinstance(result, Store):
        text = json.dumps(model_store_view(result), indent=1)
    elif isinstance(result, BaseModel):
        text = result.model_dump_json(indent=1)
    elif isinstance(result, list):
        text = json.dumps(
            [r.model_dump(mode="json") if isinstance(r, BaseModel) else r for r in result], indent=1, default=str
        )
    else:
        text = json.dumps(result, indent=1, default=str)
    limit = int(max_tokens * CHARS_PER_TOKEN)
    if len(text) <= limit:
        return text, False
    cut = text.rfind("\n## ", 0, limit)
    if cut < limit // 2:
        cut = text.rfind("\n\n", 0, limit)
    if cut < limit // 2:
        cut = limit
    return text[:cut] + "\n[The rest of this result was cut because it passed the size limit.]", True
