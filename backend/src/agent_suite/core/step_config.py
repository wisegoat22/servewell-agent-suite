"""configs/steps.yaml: models, effort, token and time limits per step, loop limits and retrieval thresholds.

Effort above medium is refused at startup unless ALLOW_HIGH_EFFORT is set.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

from agent_suite.config import get_settings

Effort = Literal["low", "medium", "high", "xhigh", "max"]
_EFFORT_ORDER = ["low", "medium", "high", "xhigh", "max"]


class Price(BaseModel):
    input: float
    output: float
    cache_read: float
    cache_write: float


class StepSettings(BaseModel):
    model: str
    effort: Effort
    prompt_version: str
    max_input_tokens: int
    max_output_tokens: int
    call_timeout_seconds: float
    step_timeout_seconds: float


class Limits(BaseModel):
    stretch_timeout_seconds: float
    max_output_tokens_ceiling: int
    question_rounds: int
    questions_per_round: int
    choices_min: int
    choices_max: int
    understand_read_tool_calls: int
    understand_model_turns: int
    diagnose_tool_calls: int
    tool_result_tokens: int
    description_chars: int
    free_text_answer_chars: int
    check_retries: int
    closing_rewrites: int
    path_changes: int
    automation_attempts: int
    store_screens: int
    guided_session_minutes: float
    question_screen_minutes: float
    approval_minutes: float


class RetrievalSettings(BaseModel):
    vector_similarity_threshold: float
    rrf_k: float
    code_token_boost: float
    device_family_boost: float
    top_documents: int
    candidates_per_search: int
    min_chunk_words: int


class StepConfig(BaseModel):
    prices_usd_per_million_tokens: dict[str, Price]
    steps: dict[str, StepSettings]
    limits: Limits
    retrieval: RetrievalSettings
    config_hash: str = ""

    def step(self, name: str) -> StepSettings:
        return self.steps[name]

    def price(self, model: str) -> Price:
        return self.prices_usd_per_million_tokens[model]


class ConfigError(ValueError):
    pass


def validate_effort(config: StepConfig, allow_high_effort: bool) -> None:
    if allow_high_effort:
        return
    ceiling = _EFFORT_ORDER.index("medium")
    too_high = [name for name, step in config.steps.items() if _EFFORT_ORDER.index(step.effort) > ceiling]
    if too_high:
        raise ConfigError(f"Effort above medium is not allowed without ALLOW_HIGH_EFFORT: {too_high}")


def load_step_config(path: Path) -> StepConfig:
    raw_text = path.read_text(encoding="utf-8")
    config = StepConfig.model_validate(yaml.safe_load(raw_text))
    config.config_hash = hashlib.sha256(raw_text.encode()).hexdigest()[:12]
    for name, step in config.steps.items():
        if step.model not in config.prices_usd_per_million_tokens:
            raise ConfigError(f"Step {name} uses {step.model}, which has no price in steps.yaml")
    validate_effort(config, get_settings().allow_high_effort)
    return config


@lru_cache(maxsize=1)
def get_step_config() -> StepConfig:
    return load_step_config(get_settings().config_dir / "steps.yaml")
