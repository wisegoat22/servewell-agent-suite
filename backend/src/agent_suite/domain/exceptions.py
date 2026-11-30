"""Exceptions with a clear meaning for the workflow and the API."""

from __future__ import annotations


class AgentSuiteError(Exception):
    """Base class for the errors this application raises on purpose."""


class NotFoundError(AgentSuiteError):
    pass


class AccessDeniedError(AgentSuiteError):
    """A person or a step asked for something outside their store or their permissions."""


class ToolNotAllowedError(AccessDeniedError):
    """A step called a tool that is not in its permission map. The call is recorded with allowed false."""


class ActionRefusedError(AgentSuiteError):
    """An action's conditions do not hold, for example an approval that has expired."""


class StaleAnswerError(AgentSuiteError):
    """An answer for a screen or a wait that is no longer current."""


class ValidationFailedError(AgentSuiteError):
    pass


# --- Model call failures, classified for the retry policy and the failure path ---------------


class LlmCallError(AgentSuiteError):
    """A model call failed. `outcome` is the value stored in llm_calls."""

    outcome = "fatal_error"
    retryable = False


class TransientLlmError(LlmCallError):
    outcome = "transient_error"
    retryable = True

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class LlmTimeoutError(TransientLlmError):
    outcome = "timeout"


class FatalLlmError(LlmCallError):
    outcome = "fatal_error"


class RefusalError(LlmCallError):
    outcome = "refusal"


class CutOffError(LlmCallError):
    outcome = "cut_off"


class SchemaError(LlmCallError):
    outcome = "schema_error"


class LimitReachedError(LlmCallError):
    """Our own guardrail stopped the call: spend cap, run budget, prompt size or a time limit."""

    outcome = "capped"

    def __init__(self, message: str, limit: str) -> None:
        super().__init__(message)
        self.limit = limit


class RetriesStoppedError(LlmCallError):
    """The store manager asked for L1 while a retry was waiting."""

    outcome = "fatal_error"
