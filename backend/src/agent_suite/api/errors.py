"""Map the application's exceptions to HTTP answers in plain words, never with a stack trace."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from agent_suite.domain.exceptions import (
    AccessDeniedError,
    ActionRefusedError,
    NotFoundError,
    StaleAnswerError,
    ValidationFailedError,
)

_STATUS: list[tuple[type[Exception], int]] = [
    (AccessDeniedError, 403),
    (NotFoundError, 404),
    (StaleAnswerError, 409),
    (ActionRefusedError, 409),
    (ValidationFailedError, 422),
]


def install_error_handlers(app: FastAPI) -> None:
    for exc_type, status in _STATUS:

        async def handler(_: Request, exc: Exception, status: int = status) -> JSONResponse:
            return JSONResponse(status_code=status, content={"detail": str(exc)})

        app.add_exception_handler(exc_type, handler)
