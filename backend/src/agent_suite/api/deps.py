"""Request dependencies: the platform, and who is asking.

The role switcher in the frontend sets X-Role and, for a store manager, X-Store-Id. This stands in for real
sign-in (Entra ID or similar in production). The API checks both on every request.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, Request

from agent_suite.domain.exceptions import AccessDeniedError
from agent_suite.domain.models import Role
from agent_suite.engine.runner import WorkflowRunner
from agent_suite.services.platform.client import PlatformClient


@dataclass(frozen=True)
class Identity:
    role: Role
    store_id: str

    def require(self, *roles: Role) -> None:
        if self.role not in roles:
            raise AccessDeniedError(f"This action needs one of these roles: {', '.join(r.value for r in roles)}.")

    def require_store(self, store_id: str) -> None:
        """A store manager may only touch tickets and assets of their own store."""
        if self.role == Role.STORE_MANAGER and store_id != self.store_id:
            raise AccessDeniedError("A store manager can only see their own store's tickets and devices.")


def get_identity(
    x_role: Annotated[str, Header()] = Role.REVIEWER.value,
    x_store_id: Annotated[str, Header()] = "",
) -> Identity:
    try:
        role = Role(x_role)
    except ValueError as exc:
        raise AccessDeniedError(f"Unknown role {x_role}.") from exc
    if role == Role.STORE_MANAGER and not x_store_id:
        raise AccessDeniedError("A store manager request must name the store.")
    return Identity(role=role, store_id=x_store_id)


def get_platform(request: Request) -> PlatformClient:
    platform: PlatformClient = request.app.state.platform
    return platform


def get_runner(request: Request) -> WorkflowRunner:
    runner: WorkflowRunner = request.app.state.runner
    return runner


IdentityDep = Annotated[Identity, Depends(get_identity)]
PlatformDep = Annotated[PlatformClient, Depends(get_platform)]
RunnerDep = Annotated[WorkflowRunner, Depends(get_runner)]
