"""The gateway's retry policy, error classes, special cases and limits (plan 18, unit tests 9 to 12)."""

from __future__ import annotations

from typing import Any

import pytest

from agent_suite.config import Settings, get_settings
from agent_suite.core.clock import FakeClock
from agent_suite.core.step_config import ConfigError, get_step_config, load_step_config, validate_effort
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.exceptions import (
    CutOffError,
    FatalLlmError,
    LimitReachedError,
    LlmTimeoutError,
    RefusalError,
    RetriesStoppedError,
    SchemaError,
    TransientLlmError,
)
from agent_suite.domain.models import StoreMessage
from agent_suite.services.costs import Usage, cost_usd, worst_case_usd
from agent_suite.services.llm_gateway import CallBudget, LlmGateway, LlmRequest, StepMeter, classify_status
from agent_suite.services.prompts import load_prompt
from tests.fakes import ScriptedTransport, json_answer, message

GOOD = StoreMessage(text="Please press the feed button.")


def gateway(transport: ScriptedTransport, clock: FakeClock, **overrides: Any) -> LlmGateway:
    settings = Settings(**{**get_settings().model_dump(), "llm_mode": "live", **overrides})
    return LlmGateway(
        settings=settings, config=get_step_config(), sessionmaker=get_sessionmaker(), clock=clock, transport=transport
    )


def request(step: str = "write_store", call_no: int = 1) -> LlmRequest:
    return LlmRequest(
        step=step,
        call_no=call_no,
        prompt=load_prompt("understand", "v1"),
        messages=[{"role": "user", "content": "hello"}],
        output_model=StoreMessage,
    )


def budget(clock: FakeClock, step_seconds: float = 480, stretch: float = 600, **kw: Any) -> CallBudget:
    now = clock.monotonic()
    return CallBudget(
        run_id=None,
        purpose="dev",
        step_deadline=now + step_seconds,
        stretch_deadline=now + stretch,
        meter=StepMeter(),
        **kw,
    )


async def test_two_passing_failures_then_success_waits_10_then_30() -> None:
    clock = FakeClock()
    transport = ScriptedTransport(
        {("write_store", 1): [TransientLlmError("503"), TransientLlmError("conn"), json_answer(GOOD)]}
    )
    response = await gateway(transport, clock).call(request(), budget(clock))
    assert response.parsed == GOOD
    assert clock.slept == [10.0, 30.0]
    assert response.attempts == 3


async def test_four_failures_end_with_the_error_after_10_30_60() -> None:
    clock = FakeClock()
    transport = ScriptedTransport({("write_store", 1): [TransientLlmError("x")] * 4})
    with pytest.raises(TransientLlmError):
        await gateway(transport, clock).call(request(), budget(clock))
    assert clock.slept == [10.0, 30.0, 60.0]
    assert transport.count() == 4


def test_error_classes() -> None:
    assert not classify_status(400, None, "bad").retryable
    assert not classify_status(401, None, "auth").retryable
    assert not classify_status(413, None, "big").retryable
    assert classify_status(429, None, "rate").retryable
    assert classify_status(503, None, "down").retryable
    assert classify_status(529, None, "overloaded").retryable
    assert classify_status(408, None, "timeout").retryable


async def test_retry_after_header_is_respected() -> None:
    clock = FakeClock()
    rate_limited = classify_status(429, "45", "slow down")
    assert isinstance(rate_limited, TransientLlmError)
    transport = ScriptedTransport({("write_store", 1): [rate_limited, json_answer(GOOD)]})
    await gateway(transport, clock).call(request(), budget(clock))
    assert clock.slept == [45.0]


async def test_a_400_fails_at_once() -> None:
    clock = FakeClock()
    transport = ScriptedTransport({("write_store", 1): [classify_status(400, None, "bad request")]})
    with pytest.raises(FatalLlmError):
        await gateway(transport, clock).call(request(), budget(clock))
    assert clock.slept == []


async def test_cut_off_output_gets_one_more_attempt_with_double_limit() -> None:
    clock = FakeClock()
    transport = ScriptedTransport({("write_store", 1): [message([], stop_reason="max_tokens"), json_answer(GOOD)]})
    await gateway(transport, clock).call(request(), budget(clock))
    assert transport.calls[1][2]["max_tokens"] == 2 * transport.calls[0][2]["max_tokens"]
    transport = ScriptedTransport({("write_store", 1): [message([], stop_reason="max_tokens")] * 2})
    with pytest.raises(CutOffError):
        await gateway(transport, clock).call(request(), budget(clock))


async def test_output_that_does_not_match_gets_one_more_attempt() -> None:
    clock = FakeClock()
    bad = message([{"type": "text", "text": '{"wrong": 1}'}])
    transport = ScriptedTransport({("write_store", 1): [bad, json_answer(GOOD)]})
    assert (await gateway(transport, clock).call(request(), budget(clock))).parsed == GOOD
    transport = ScriptedTransport({("write_store", 1): [bad, bad]})
    with pytest.raises(SchemaError):
        await gateway(transport, clock).call(request(), budget(clock))


async def test_refusal_is_not_retried() -> None:
    clock = FakeClock()
    transport = ScriptedTransport({("write_store", 1): [message([], stop_reason="refusal")]})
    with pytest.raises(RefusalError):
        await gateway(transport, clock).call(request(), budget(clock))
    assert transport.count() == 1


async def test_refusal_fallback_answer_is_recorded() -> None:
    clock = FakeClock()
    iterations = [
        {
            "type": "message",
            "model": "claude-opus-5-5",
            "input_tokens": 1000,
            "output_tokens": 0,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
        {
            "type": "fallback_message",
            "model": "claude-opus-5",
            "input_tokens": 1000,
            "output_tokens": 200,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
    ]
    answer = json_answer(GOOD, model="claude-opus-5", iterations=iterations)
    meter_budget = budget(clock)
    response = await gateway(ScriptedTransport({("write_store", 1): [answer]}), clock).call(request(), meter_budget)
    assert response.fallback_model == "claude-opus-5"
    assert meter_budget.meter.fallback_models == ["claude-opus-5"]


async def test_opus_requests_opt_into_the_server_side_fallback() -> None:
    clock = FakeClock()
    transport = ScriptedTransport({("write_store", 1): [json_answer(GOOD)]})
    await gateway(transport, clock).call(request(), budget(clock))
    params = transport.calls[0][2]
    assert params["fallbacks"] == "default"
    assert "temperature" not in params and "thinking" not in params
    assert params["output_config"]["effort"] == "low"


async def test_spend_cap_uses_the_worst_case_of_the_call() -> None:
    clock = FakeClock()
    transport = ScriptedTransport({("write_store", 1): [json_answer(GOOD)]})
    with pytest.raises(LimitReachedError) as caught:
        await gateway(transport, clock, max_spend_usd=0.0001).call(request(), budget(clock))
    assert caught.value.limit == "spend_total"
    assert transport.count() == 0


async def test_prompt_size_limit_fails_the_step() -> None:
    clock = FakeClock()
    big = request()
    big.messages = [{"role": "user", "content": "word " * 30000}]
    with pytest.raises(LimitReachedError) as caught:
        await gateway(ScriptedTransport(), clock).call(big, budget(clock))
    assert caught.value.limit == "prompt_size"


async def test_retries_stop_early_when_the_wait_would_pass_the_step_limit() -> None:
    clock = FakeClock()
    transport = ScriptedTransport({("write_store", 1): [TransientLlmError("x")] * 4})
    with pytest.raises(TransientLlmError):
        await gateway(transport, clock).call(request(), budget(clock, step_seconds=35))
    assert clock.slept == [10.0]


async def test_call_time_limit_counts_as_a_timeout_and_is_retried() -> None:
    clock = FakeClock()
    transport = ScriptedTransport({("write_store", 1): [LlmTimeoutError("slow"), json_answer(GOOD)]})
    await gateway(transport, clock).call(request(), budget(clock))
    assert clock.slept == [10.0]


async def test_time_left_caps_the_attempt() -> None:
    clock = FakeClock()
    seen: list[float] = []

    class Capture(ScriptedTransport):
        async def send(self, params: dict[str, Any], time_limit_s: float, step: str, call_no: int) -> dict[str, Any]:
            seen.append(time_limit_s)
            return json_answer(GOOD)

    await gateway(Capture(), clock).call(request(), budget(clock, step_seconds=20))
    assert seen == [20.0]  # below the 30-second call limit of the writers


async def test_send_to_l1_stops_a_waiting_retry() -> None:
    import asyncio

    clock = FakeClock()
    event = asyncio.Event()
    event.set()
    transport = ScriptedTransport({("write_store", 1): [TransientLlmError("x"), json_answer(GOOD)]})
    with pytest.raises(RetriesStoppedError):
        await gateway(transport, clock).call(request(), budget(clock, cancel_event=event))


async def test_down_mode_fails_every_call_as_a_connection_error() -> None:
    clock = FakeClock()
    with pytest.raises(TransientLlmError):
        await gateway(ScriptedTransport(), clock, llm_mode="down").call(request(), budget(clock))
    assert clock.slept == [10.0, 30.0, 60.0]


def test_cost_calculation() -> None:
    config = get_step_config()
    usage = Usage(input_tokens=1_000_000, output_tokens=100_000, cache_read_tokens=1_000_000, cache_write_tokens=0)
    assert cost_usd(config, "claude-opus-5-5", usage) == pytest.approx(4.0 + 2.0 + 0.2)
    assert worst_case_usd(config, "claude-opus-5-5", 10_000, 4_000) == pytest.approx((10_000 * 5 + 4_000 * 20) / 1e6)


def test_effort_above_medium_is_refused_at_startup(tmp_path: Any) -> None:
    config = get_step_config().model_copy(deep=True)
    config.steps["diagnose"].effort = "high"
    with pytest.raises(ConfigError):
        validate_effort(config, allow_high_effort=False)
    validate_effort(config, allow_high_effort=True)
    assert load_step_config(get_settings().config_dir / "steps.yaml").limits.question_rounds == 5


def test_a_recording_key_ignores_times_and_run_ids() -> None:
    from agent_suite.services.replay import request_hash

    first = {"messages": [{"role": "user", "content": "observed 2026-11-21T08:10:00.123+00:00 in RUN-0123456789ab"}]}
    later = {"messages": [{"role": "user", "content": "observed 2026-11-22T09:44:13.987+00:00 in RUN-ba9876543210"}]}
    other = {"messages": [{"role": "user", "content": "observed 2026-11-21T08:10:00+00:00 on another printer"}]}
    assert request_hash(first) == request_hash(later) != request_hash(other)
