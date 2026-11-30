"""Scripted model responses for tests: hand-written answers keyed by step and call number.

No test uses hash replay, because a prompt change breaks every hash and a real model will not give a refusal
or three incomplete rounds on demand.
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from typing import Any

from pydantic import BaseModel

Item = dict[str, Any] | Exception


class ScriptedTransport:
    def __init__(self, script: dict[tuple[str, int], list[Item]] | None = None) -> None:
        self.script: dict[tuple[str, int], list[Item]] = defaultdict(list)
        for key, items in (script or {}).items():
            self.script[key].extend(items)
        self.calls: list[tuple[str, int, dict[str, Any]]] = []

    def add(self, step: str, call_no: int, *items: Item) -> None:
        self.script[(step, call_no)].extend(items)

    async def send(self, params: dict[str, Any], time_limit_s: float, step: str, call_no: int) -> dict[str, Any]:
        self.calls.append((step, call_no, params))
        queue = self.script.get((step, call_no))
        if not queue:
            raise AssertionError(f"No scripted response for {step} call {call_no}")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def count_tokens(self, params: dict[str, Any]) -> int | None:
        return None

    def count(self, step: str | None = None) -> int:
        return sum(1 for s, _, _ in self.calls if step is None or s == step)


def message(
    content: list[dict[str, Any]],
    stop_reason: str = "end_turn",
    model: str = "claude-opus-5-5",
    input_tokens: int = 1200,
    output_tokens: int = 300,
    iterations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    usage: dict[str, Any] = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
    }
    if iterations is not None:
        usage["iterations"] = iterations
    return {
        "id": f"msg_{uuid.uuid4().hex[:10]}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop_reason,
        "usage": usage,
    }


def json_answer(value: BaseModel | dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    payload = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
    return message(
        [{"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "text", "text": json.dumps(payload)}],
        **kwargs,
    )


def tool_call(name: str, arguments: dict[str, Any], tool_id: str | None = None) -> dict[str, Any]:
    return {"type": "tool_use", "id": tool_id or f"toolu_{uuid.uuid4().hex[:10]}", "name": name, "input": arguments}


def tool_turn(*calls: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    return message([{"type": "thinking", "thinking": "", "signature": "sig"}, *calls], stop_reason="tool_use", **kwargs)


def ready(**kwargs: Any) -> dict[str, Any]:
    """A tool-loop turn that ends without a tool call, before the final structured call."""
    return message(
        [{"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "text", "text": "Ready."}], **kwargs
    )
