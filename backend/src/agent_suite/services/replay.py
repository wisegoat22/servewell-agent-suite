"""Record and replay of model responses, keyed by a hash of the request.

Record mode saves each live response. Replay mode serves saved responses and makes no network call; the
demo may use it as a fallback, and the interface then shows a badge. Tests do not use hash replay: they
use scripted responses, because a prompt change breaks every hash.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

_VOLATILE = (
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[+-]\d{2}:\d{2}|Z)?"), "<time>"),
    (re.compile(r"RUN-[0-9a-f]{12}"), "<run>"),
    (re.compile(r"APR-[0-9a-f]{12}"), "<approval>"),
)


def request_hash(params: dict[str, Any]) -> str:
    """The key of a recorded answer. Times and ids that change on every run, such as the time of the simulated
    device reading after a demo reset, are replaced first, so a recorded demo replays after a reset."""
    stable = {key: params[key] for key in sorted(params) if key not in {"betas", "fallbacks"}}
    text = json.dumps(stable, sort_keys=True, default=str)
    for pattern, placeholder in _VOLATILE:
        text = pattern.sub(placeholder, text)
    return hashlib.sha256(text.encode()).hexdigest()


class RecordingStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _path(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def save(self, key: str, step: str, message: dict[str, Any]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        self._path(key).write_text(json.dumps({"step": step, "message": message}), encoding="utf-8")

    def load(self, key: str) -> dict[str, Any] | None:
        path = self._path(key)
        if not path.exists():
            return None
        message: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))["message"]
        return message
