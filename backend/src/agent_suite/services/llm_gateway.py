"""The one module that talks to Claude.

It applies the retry policy and every limit, records each attempt in llm_calls with its tokens, cost and
time, adds the cost to the spend ledger, and supports four modes: live, record, replay and down.

Retry policy: a timeout, a connection error and HTTP 408, 409, 429 and 5xx are tried again after 10, 30 and
60 seconds (or a longer retry-after). Other 4xx errors and our own caps fail at once. An output cut off at
its limit gets one more attempt with double the limit; an output that does not match its model gets one
more attempt. A refusal is not retried: on Opus the server-side fallback lets another model answer inside
the same call, and the timeline says so. A retry never changes the model or raises the effort.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic
from anthropic import transform_schema
from pydantic import BaseModel, ValidationError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_suite.config import Settings
from agent_suite.core.clock import Clock
from agent_suite.core.step_config import StepConfig, StepSettings
from agent_suite.db.models import LlmCallRow, RunRow
from agent_suite.domain.exceptions import (
    CutOffError,
    FatalLlmError,
    LimitReachedError,
    LlmCallError,
    LlmTimeoutError,
    RefusalError,
    RetriesStoppedError,
    SchemaError,
    TransientLlmError,
)
from agent_suite.services.costs import Usage, cost_usd, record_spend, total_spend, worst_case_usd
from agent_suite.services.prompts import Prompt
from agent_suite.services.replay import RecordingStore, request_hash

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
MODELS_WITH_FALLBACK = {"claude-opus-5-5"}
CHARS_PER_TOKEN = 3.5
RETRYABLE_STATUS = {408, 409, 429}


# --- What a call needs and what it returns -------------------------------------------------------


@dataclass
class LlmRequest:
    step: str  # the settings name in steps.yaml: understand, diagnose, check, write_store, ...
    call_no: int
    prompt: Prompt
    system_extra: str = ""
    messages: list[dict[str, Any]] = field(default_factory=list)
    tools: list[dict[str, Any]] | None = None
    output_model: type[BaseModel] | None = None
    tool_choice: dict[str, Any] | None = None
    cache_conversation: bool = True  # False for a last call whose conversation nothing reads again


@dataclass
class StepMeter:
    """Totals for the step being run, summed by the node wrapper into run_steps."""

    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    calls: int = 0
    attempts: int = 0
    fallback_models: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class RetryNotice:
    step: str
    next_attempt: int
    of_attempts: int
    wait_seconds: float
    reason: str


@dataclass
class CallBudget:
    run_id: str | None
    purpose: str
    step_deadline: float  # clock.monotonic() value
    stretch_deadline: float
    meter: StepMeter
    cancel_event: asyncio.Event | None = None
    on_retry_wait: Callable[[RetryNotice | None], Awaitable[None]] | None = None


@dataclass
class LlmResponse:
    content: list[dict[str, Any]]
    stop_reason: str
    model: str
    usage: Usage
    cost_usd: float
    fallback_model: str | None
    parsed: BaseModel | None
    attempts: int
    replayed: bool

    @property
    def tool_uses(self) -> list[dict[str, Any]]:
        return [block for block in self.content if block.get("type") == "tool_use"]

    @property
    def text(self) -> str:
        return "".join(block.get("text", "") for block in self.content if block.get("type") == "text")


# --- Transports: the real API, or scripted responses in tests --------------------------------------


class LlmTransport(Protocol):
    async def send(self, params: dict[str, Any], time_limit_s: float, step: str, call_no: int) -> dict[str, Any]: ...

    async def count_tokens(self, params: dict[str, Any]) -> int | None: ...


class AnthropicTransport:
    """The official SDK, async client, with its own retries off so that one retry policy applies."""

    def __init__(self, api_key: str) -> None:
        self._client = anthropic.AsyncAnthropic(api_key=api_key, max_retries=0, timeout=900.0)

    async def send(self, params: dict[str, Any], time_limit_s: float, step: str, call_no: int) -> dict[str, Any]:
        try:
            async with asyncio.timeout(time_limit_s):
                async with self._client.beta.messages.stream(**params) as stream:
                    message = await stream.get_final_message()
        except TimeoutError as exc:
            raise LlmTimeoutError(f"No complete answer within {time_limit_s:.0f} seconds.") from exc
        except anthropic.APITimeoutError as exc:
            raise LlmTimeoutError("The request timed out.") from exc
        except anthropic.APIConnectionError as exc:
            raise TransientLlmError(f"Connection error: {type(exc).__name__}") from exc
        except anthropic.APIStatusError as exc:
            raise classify_status(exc.status_code, exc.response.headers.get("retry-after"), str(exc.message)) from exc
        result: dict[str, Any] = message.model_dump(mode="json", exclude_none=True)
        return result

    async def count_tokens(self, params: dict[str, Any]) -> int | None:
        allowed = {key: params[key] for key in ("model", "system", "messages", "tools") if key in params}
        try:
            counted = await self._client.messages.count_tokens(**allowed)
        except anthropic.APIError:
            return None
        return int(counted.input_tokens)


def classify_status(status: int, retry_after: str | None, message: str) -> LlmCallError:
    if status in RETRYABLE_STATUS or status >= 500:
        wait = None
        if retry_after:
            try:
                wait = float(retry_after)
            except ValueError:
                wait = None
        return TransientLlmError(f"HTTP {status}: {message[:200]}", retry_after=wait)
    return FatalLlmError(f"HTTP {status}: {message[:200]}")


class DownTransport:
    """LLM_MODE=down: every call fails like a connection error, to show and test the failure path."""

    async def send(self, params: dict[str, Any], time_limit_s: float, step: str, call_no: int) -> dict[str, Any]:
        raise TransientLlmError("The assistant is switched off (down mode).")

    async def count_tokens(self, params: dict[str, Any]) -> int | None:
        return None


# --- The gateway ---------------------------------------------------------------------------------------


class LlmGateway:
    def __init__(
        self,
        *,
        settings: Settings,
        config: StepConfig,
        sessionmaker: async_sessionmaker[AsyncSession],
        clock: Clock,
        transport: LlmTransport | None = None,
        recordings: RecordingStore | None = None,
    ) -> None:
        self.settings = settings
        self.config = config
        self._sessionmaker = sessionmaker
        self.clock = clock
        self._transport = transport
        self._recordings = recordings or RecordingStore(settings.recordings_dir)
        self.mode: str = settings.llm_mode
        self._recent: deque[str] = deque(maxlen=5)
        self.retrying_runs: set[str] = set()

    # --- mode and health ---

    def set_down(self, down: bool) -> None:
        self.mode = "down" if down else self.settings.llm_mode if self.settings.llm_mode != "down" else "live"

    @property
    def replaying(self) -> bool:
        return self.mode == "replay"

    def health(self) -> str:
        if self.mode == "down":
            return "down"
        if self.retrying_runs:
            return "retrying"
        if self._recent and self._recent[-1] in {"transient_error", "timeout", "fatal_error"}:
            return "down"
        return "ok"

    def _transport_for_mode(self) -> LlmTransport:
        if self.mode == "down":
            return DownTransport()
        if self._transport is not None:
            return self._transport
        if not self.settings.has_api_key:
            raise FatalLlmError("ANTHROPIC_API_KEY is not set, so the model cannot be called.")
        assert self.settings.anthropic_api_key is not None
        self._transport = AnthropicTransport(self.settings.anthropic_api_key.get_secret_value())
        return self._transport

    # --- building the request ---

    def build_params(self, request: LlmRequest, step: StepSettings, max_tokens: int) -> dict[str, Any]:
        system: list[dict[str, Any]] = [
            {"type": "text", "text": request.prompt.text, "cache_control": {"type": "ephemeral"}}
        ]
        if request.system_extra:
            system.append({"type": "text", "text": request.system_extra})
        output_config: dict[str, Any] = {"effort": step.effort}
        if request.output_model is not None:
            output_config["format"] = {"type": "json_schema", "schema": transform_schema(request.output_model)}
        params: dict[str, Any] = {
            "model": step.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": request.messages,
            "output_config": output_config,
        }
        if request.tools:
            params["tools"] = request.tools
            if request.tool_choice is not None:
                params["tool_choice"] = request.tool_choice
        if len(request.messages) > 1 and request.cache_conversation:
            params["cache_control"] = {"type": "ephemeral"}
        if step.model in MODELS_WITH_FALLBACK:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    def estimate_tokens(self, params: dict[str, Any]) -> int:
        size = len(
            json.dumps({k: params.get(k) for k in ("system", "messages", "tools", "output_config")}, default=str)
        )
        return int(size / CHARS_PER_TOKEN)

    async def prompt_tokens(self, request: LlmRequest) -> int:
        """The prompt size of a request, estimated from characters, and counted by the API when the estimate is
        within a fifth of the step's limit."""
        step = self.config.step(request.step)
        params = self.build_params(request, step, step.max_output_tokens)
        estimate = self.estimate_tokens(params)
        if estimate >= 0.8 * step.max_input_tokens and self.mode in {"live", "record"} and self.settings.has_api_key:
            counted = await self._transport_for_mode().count_tokens(params)
            if counted is not None:
                return counted
        return estimate

    async def fits(self, request: LlmRequest) -> bool:
        return await self.prompt_tokens(request) <= self.config.step(request.step).max_input_tokens

    # --- the call ---

    async def call(self, request: LlmRequest, budget: CallBudget) -> LlmResponse:
        step = self.config.step(request.step)
        delays = list(self.settings.retry_delays_seconds)
        max_tokens = step.max_output_tokens
        ceiling = self.config.limits.max_output_tokens_ceiling
        attempt = 0
        transient_failures = 0
        cut_off_retry_used = False
        schema_retry_used = False
        waited_before = 0.0
        try:
            while True:
                attempt += 1
                params = self.build_params(request, step, max_tokens)
                await self._check_limits(request, step, params, max_tokens, budget, attempt)
                remaining = min(budget.step_deadline, budget.stretch_deadline) - self.clock.monotonic()
                if remaining <= 0:
                    await self._record(
                        request, step, budget, attempt, "capped", Usage(), 0.0, 0, waited_before, "time limit"
                    )
                    raise LimitReachedError("The time limit for this step ran out.", "time")
                timeout = min(step.call_timeout_seconds, remaining)
                started = self.clock.monotonic()
                try:
                    message, replayed = await self._send(params, timeout, request)
                except TransientLlmError as exc:
                    duration = int((self.clock.monotonic() - started) * 1000)
                    await self._record(
                        request, step, budget, attempt, exc.outcome, Usage(), 0.0, duration, waited_before, str(exc)
                    )
                    if transient_failures >= len(delays):
                        raise
                    wait = max(delays[transient_failures], exc.retry_after or 0.0)
                    transient_failures += 1
                    deadline = min(budget.step_deadline, budget.stretch_deadline)
                    if self.clock.monotonic() + wait >= deadline:
                        budget.meter.notes.append("Retries stopped early: the next wait would pass the time limit.")
                        raise
                    await self._wait(request, budget, attempt + 1, len(delays) + 1, wait, str(exc))
                    waited_before = wait
                    continue
                except LlmCallError as exc:
                    duration = int((self.clock.monotonic() - started) * 1000)
                    await self._record(
                        request, step, budget, attempt, exc.outcome, Usage(), 0.0, duration, waited_before, str(exc)
                    )
                    raise
                waited_before_this = waited_before
                waited_before = 0.0
                duration = int((self.clock.monotonic() - started) * 1000)
                usage, cost, served_model, fallback_model = self._usage_and_cost(message, step.model)
                stop_reason = str(message.get("stop_reason") or "")
                content = list(message.get("content") or [])
                outcome = "ok"
                error = None
                parsed: BaseModel | None = None
                if stop_reason == "refusal":
                    outcome, error = "refusal", "The model declined this request."
                elif stop_reason == "max_tokens":
                    outcome, error = "cut_off", f"The answer was cut off at {max_tokens} output tokens."
                elif request.output_model is not None and not any(b.get("type") == "tool_use" for b in content):
                    text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
                    try:
                        parsed = request.output_model.model_validate_json(text)
                    except ValidationError as exc:
                        outcome, error = (
                            "schema_error",
                            f"The answer did not match {request.output_model.__name__}: {exc.error_count()} error(s).",
                        )
                await self._record(
                    request,
                    step,
                    budget,
                    attempt,
                    outcome,
                    usage,
                    cost,
                    duration,
                    waited_before_this,
                    error,
                    model=served_model,
                    fallback_model=fallback_model,
                    replayed=replayed,
                )
                if fallback_model:
                    budget.meter.fallback_models.append(fallback_model)
                    budget.meter.notes.append(f"A refusal fallback answered: {fallback_model}.")
                if outcome == "refusal":
                    raise RefusalError(error or "refusal")
                if outcome == "cut_off":
                    if cut_off_retry_used or max_tokens >= ceiling:
                        raise CutOffError(error or "cut off")
                    cut_off_retry_used = True
                    max_tokens = min(max_tokens * 2, ceiling)
                    budget.meter.notes.append(f"Output was cut off; one more attempt with {max_tokens} tokens.")
                    continue
                if outcome == "schema_error":
                    if schema_retry_used:
                        raise SchemaError(error or "schema error")
                    schema_retry_used = True
                    budget.meter.notes.append("Output did not match its model; one more attempt.")
                    continue
                budget.meter.calls += 1
                return LlmResponse(
                    content=content,
                    stop_reason=stop_reason,
                    model=served_model,
                    usage=usage,
                    cost_usd=cost,
                    fallback_model=fallback_model,
                    parsed=parsed,
                    attempts=attempt,
                    replayed=replayed,
                )
        finally:
            if budget.run_id:
                self.retrying_runs.discard(budget.run_id)
            if budget.on_retry_wait is not None:
                await budget.on_retry_wait(None)

    async def _send(
        self, params: dict[str, Any], time_limit_s: float, request: LlmRequest
    ) -> tuple[dict[str, Any], bool]:
        key = request_hash(params)
        if self.mode == "replay":
            recorded = self._recordings.load(key)
            if recorded is None:
                raise FatalLlmError("Replay mode has no recorded answer for this request.")
            return recorded, True
        message = await self._transport_for_mode().send(params, time_limit_s, request.step, request.call_no)
        if self.mode == "record":
            self._recordings.save(key, request.step, message)
        return message, False

    async def _wait(
        self, request: LlmRequest, budget: CallBudget, next_attempt: int, of_attempts: int, wait: float, reason: str
    ) -> None:
        if budget.run_id:
            self.retrying_runs.add(budget.run_id)
        if budget.on_retry_wait is not None:
            await budget.on_retry_wait(RetryNotice(request.step, next_attempt, of_attempts, wait, reason))
        budget.meter.notes.append(f"Attempt {next_attempt} of {of_attempts} after {wait:.0f} seconds.")
        cancel = budget.cancel_event or asyncio.Event()
        cancelled = await self.clock.sleep_or_until(wait, cancel)
        if cancelled:
            raise RetriesStoppedError("The store manager asked for an L1 person while the assistant was retrying.")

    async def _check_limits(
        self,
        request: LlmRequest,
        step: StepSettings,
        params: dict[str, Any],
        max_tokens: int,
        budget: CallBudget,
        attempt: int,
    ) -> int:
        prompt_tokens = self.estimate_tokens(params)
        if prompt_tokens > step.max_input_tokens:
            await self._record(request, step, budget, attempt, "capped", Usage(), 0.0, 0, 0, "prompt too large")
            raise LimitReachedError(
                f"The prompt is larger than the {step.max_input_tokens}-token limit.", "prompt_size"
            )
        if self.mode in {"replay", "down"}:
            return prompt_tokens
        async with self._sessionmaker() as session:
            spent = await total_spend(session)
            run_cost = 0.0
            if budget.run_id:
                row = await session.get(RunRow, budget.run_id)
                run_cost = row.total_cost_usd if row else 0.0
        worst = worst_case_usd(self.config, step.model, prompt_tokens, max_tokens)
        if spent + worst > self.settings.max_spend_usd:
            await self._record(request, step, budget, attempt, "capped", Usage(), 0.0, 0, 0, "spending cap")
            raise LimitReachedError(
                f"This call could pass the spending cap of {self.settings.max_spend_usd:.2f} US dollars.", "spend_total"
            )
        if run_cost >= self.settings.max_run_cost_usd:
            await self._record(request, step, budget, attempt, "capped", Usage(), 0.0, 0, 0, "run budget")
            raise LimitReachedError(
                f"This run has spent its limit of {self.settings.max_run_cost_usd:.2f} US dollars.", "spend_run"
            )
        return prompt_tokens

    def _usage_and_cost(self, message: dict[str, Any], requested: str) -> tuple[Usage, float, str, str | None]:
        usage_raw = message.get("usage") or {}
        served = str(message.get("model") or requested)
        iterations = usage_raw.get("iterations") or []
        fallback_model = None
        if iterations:
            total = Usage()
            cost = 0.0
            for item in iterations:
                if item.get("type") not in {"message", "fallback_message"}:
                    continue
                model = str(item.get("model") or requested)
                if item.get("type") == "fallback_message":
                    fallback_model = model
                part = Usage(
                    int(item.get("input_tokens") or 0),
                    int(item.get("output_tokens") or 0),
                    int(item.get("cache_read_input_tokens") or 0),
                    int(item.get("cache_creation_input_tokens") or 0),
                )
                total = total + part
                cost += cost_usd(
                    self.config, model if model in self.config.prices_usd_per_million_tokens else requested, part
                )
            return total, cost, served, fallback_model
        usage = Usage(
            int(usage_raw.get("input_tokens") or 0),
            int(usage_raw.get("output_tokens") or 0),
            int(usage_raw.get("cache_read_input_tokens") or 0),
            int(usage_raw.get("cache_creation_input_tokens") or 0),
        )
        price_model = served if served in self.config.prices_usd_per_million_tokens else requested
        return usage, cost_usd(self.config, price_model, usage), served, None

    async def _record(
        self,
        request: LlmRequest,
        step: StepSettings,
        budget: CallBudget,
        attempt: int,
        outcome: str,
        usage: Usage,
        cost: float,
        duration_ms: int,
        waited_s: float,
        error: str | None,
        *,
        model: str | None = None,
        fallback_model: str | None = None,
        replayed: bool = False,
    ) -> None:
        self._recent.append(outcome)
        budget.meter.attempts += 1
        live = not replayed and self.mode != "replay"
        if live:
            budget.meter.usage = budget.meter.usage + usage
            budget.meter.cost_usd += cost
        async with self._sessionmaker() as session:
            session.add(
                LlmCallRow(
                    run_id=budget.run_id,
                    step=request.step,
                    call_no=request.call_no,
                    attempt=attempt,
                    model=model or step.model,
                    effort=step.effort,
                    prompt_id=request.prompt.id,
                    prompt_version=request.prompt.version,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cache_read_tokens=usage.cache_read_tokens,
                    cache_write_tokens=usage.cache_write_tokens,
                    cost_usd=cost,
                    duration_ms=duration_ms,
                    waited_ms_before=int(waited_s * 1000),
                    outcome=outcome,
                    error_message=error,
                    fallback_model=fallback_model,
                    llm_mode="replay" if replayed else self.mode,
                )
            )
            if live and cost > 0:
                await record_spend(
                    session,
                    purpose=budget.purpose,
                    run_id=budget.run_id,
                    model=model or step.model,
                    usage=usage,
                    cost=cost,
                )
                if budget.run_id:
                    await session.execute(
                        update(RunRow)
                        .where(RunRow.run_id == budget.run_id)
                        .values(
                            total_cost_usd=RunRow.total_cost_usd + cost,
                            input_tokens=RunRow.input_tokens + usage.input_tokens,
                            output_tokens=RunRow.output_tokens + usage.output_tokens,
                            cache_read_tokens=RunRow.cache_read_tokens + usage.cache_read_tokens,
                            cache_write_tokens=RunRow.cache_write_tokens + usage.cache_write_tokens,
                        )
                    )
            elif replayed and budget.run_id:
                await session.execute(update(RunRow).where(RunRow.run_id == budget.run_id).values(replayed=True))
            await session.commit()
