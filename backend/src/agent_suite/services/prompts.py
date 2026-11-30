"""Prompt files: configs/prompts/<step>/<version>.md, each with a small header (id, version, step).

The loader records the id and version on every model call, so a reader can tell which prompt produced a step.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from functools import lru_cache

import yaml

from agent_suite.config import get_settings

REQUIRED_SECTIONS = (
    "PERSONA",
    "AIM",
    "CONTEXT",
    "INSTRUCTIONS",
    "RULES",
    "CONSTRAINTS",
    "DEFINITIONS",
    "GOOD ANSWER",
    "BAD ANSWER",
)


@dataclass(frozen=True)
class Prompt:
    id: str
    version: str
    step: str
    text: str
    sha: str


class PromptError(ValueError):
    pass


def parse_prompt(raw: str, source: str) -> Prompt:
    if not raw.startswith("---"):
        raise PromptError(f"{source} has no header.")
    _, header, body = raw.split("---", 2)
    meta = yaml.safe_load(header) or {}
    for key in ("id", "version", "step"):
        if key not in meta:
            raise PromptError(f"{source} header misses {key}.")
    missing = [s for s in REQUIRED_SECTIONS if f"# {s}" not in body]
    if missing:
        raise PromptError(f"{source} misses sections: {missing}")
    text = body.strip()
    return Prompt(
        id=str(meta["id"]),
        version=str(meta["version"]),
        step=str(meta["step"]),
        text=text,
        sha=hashlib.sha256(text.encode()).hexdigest()[:12],
    )


@lru_cache(maxsize=32)
def load_prompt(step: str, version: str) -> Prompt:
    path = get_settings().config_dir / "prompts" / step / f"{version}.md"
    return parse_prompt(path.read_text(encoding="utf-8"), str(path))
