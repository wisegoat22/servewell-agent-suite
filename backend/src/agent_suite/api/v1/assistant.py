"""The assistant's health for L1's banner, and the demo switches.

The demo routes work only when APP_ENV is dev and only for the reviewer role.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from agent_suite.api.deps import IdentityDep, RunnerDep
from agent_suite.api.schemas.runs import Accepted
from agent_suite.config import get_settings
from agent_suite.domain.exceptions import AccessDeniedError
from agent_suite.domain.models import Role
from agent_suite.services.demo import reset_demo

router = APIRouter(tags=["assistant and demo"])


class AssistantHealth(BaseModel):
    status: str
    mode: str


class AssistantSwitch(BaseModel):
    down: bool


@router.get("/assistant/health", response_model=AssistantHealth)
async def assistant_health(runner: RunnerDep) -> AssistantHealth:
    """ok, retrying or down, from the most recent model calls; back to ok on the next call that works."""
    return AssistantHealth(status=runner.gateway.health(), mode=runner.gateway.mode)


def require_demo(identity: IdentityDep) -> None:
    identity.require(Role.REVIEWER)
    if not get_settings().is_dev:
        raise AccessDeniedError("The demo switches work only in the dev environment.")


@router.post("/demo/assistant", response_model=AssistantHealth)
async def switch_assistant(body: AssistantSwitch, identity: IdentityDep, runner: RunnerDep) -> AssistantHealth:
    """Turn the gateway's down mode on or off while the service runs, to show the failure path."""
    require_demo(identity)
    runner.gateway.set_down(body.down)
    return AssistantHealth(status=runner.gateway.health(), mode=runner.gateway.mode)


@router.post("/demo/reset", response_model=Accepted)
async def demo_reset(identity: IdentityDep) -> Accepted:
    """Reset the demo device status and reopen the sample tickets that demo runs touched."""
    require_demo(identity)
    await reset_demo()
    return Accepted()
