"""The one wrapper around every working node.

It records the step in the timeline with its time, tokens and cost, and turns a failure into a route to the
failure node with the failed step stored in the state. It never catches LangGraph's own pause signal.
Nodes that wait for a person are not wrapped: the runner records their waits.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from langgraph.errors import GraphBubbleUp
from langgraph.runtime import Runtime

from agent_suite.domain.exceptions import LlmCallError, RetriesStoppedError
from agent_suite.domain.models import StepError
from agent_suite.engine.deps import RunDeps
from agent_suite.engine.state import WorkflowState
from agent_suite.services.llm_gateway import StepMeter

log = logging.getLogger(__name__)

NodeBody = Callable[[WorkflowState, RunDeps, StepMeter], Awaitable[dict[str, Any]]]


class Node(Protocol):
    __name__: str

    def __call__(self, state: WorkflowState, *, runtime: Runtime[RunDeps]) -> Awaitable[dict[str, Any]]: ...


SUMMARY = "_summary"
DETAIL = "_detail"


def failure_kind(exc: BaseException) -> str:
    """assistant_unavailable when the model service or a limit stopped the step, failed when our code did."""
    if isinstance(exc, RetriesStoppedError):
        return "sent_to_l1"
    if isinstance(exc, LlmCallError):
        return "assistant_unavailable"
    return "failed"


def step_node(step: str) -> Callable[[NodeBody], Node]:
    def decorate(body: NodeBody) -> Node:
        # No functools.wraps: LangGraph reads this function's own signature to pass the runtime.
        async def node(state: WorkflowState, *, runtime: Runtime[RunDeps]) -> dict[str, Any]:
            deps = runtime.context
            seq = await deps.recorder.start(state.run_id, step)
            meter = StepMeter()
            try:
                update = await body(state, deps, meter)
            except GraphBubbleUp:
                raise
            except Exception as exc:
                kind = failure_kind(exc)
                log.warning("Step %s failed for run %s: %s", step, state.run_id, type(exc).__name__)
                await deps.recorder.finish(
                    state.run_id,
                    seq,
                    status="failed",
                    summary=f"{step} could not finish: {exc}",
                    meter=meter,
                    error_class=type(exc).__name__,
                    error_message=str(exc),
                )
                error = StepError(step=step, error_class=kind, message=str(exc)[:500], at=deps.clock.now().isoformat())
                return {
                    "failed_step": step,
                    "failed_node": body.__name__,
                    "errors": [*state.errors, error],
                    "route": "failure",
                }
            summary = str(update.pop(SUMMARY, ""))
            detail = update.pop(DETAIL, {})
            await deps.recorder.finish(state.run_id, seq, status="done", summary=summary, detail=detail, meter=meter)
            return update

        node.__name__ = body.__name__
        node.__doc__ = body.__doc__
        return node

    return decorate
