"""What the Home and Review pages read: stores, the run list, stats, scorecards and governance.
Only the reviewer may suspend or activate an automation policy, and the change is audited."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select, update

from agent_suite.api.deps import IdentityDep, PlatformDep, RunnerDep
from agent_suite.api.schemas.runs import Accepted
from agent_suite.config import get_settings
from agent_suite.db.models import AutomationPolicyRow, RunRow, ScorecardRunRow, StoreRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.domain.exceptions import NotFoundError
from agent_suite.domain.models import Asset, Role
from agent_suite.evaluation.stats_report import stats_bundle
from agent_suite.evaluation.ticket_stats import run_stats, ticket_numbers
from agent_suite.services.audit import audit
from agent_suite.services.governance import governance_view
from agent_suite.services.platform.embeddings import embedding_load_error

router = APIRouter(tags=["review"])


class PolicyStatus(BaseModel):
    status: Literal["active", "suspended"]


@router.get("/stores", response_model=list[dict[str, str]])
async def stores() -> list[dict[str, str]]:
    async with get_sessionmaker()() as session:
        rows = list(await session.scalars(select(StoreRow).order_by(StoreRow.store_id)))
    return [{"store_id": r.store_id, "name": r.store_name, "city": r.city, "store_type": r.store_type} for r in rows]


@router.get("/stores/{store_id}/assets", response_model=list[Asset])
async def store_assets(store_id: str, identity: IdentityDep, platform: PlatformDep) -> list[Asset]:
    identity.require_store(store_id)
    return await platform.list_store_assets(store_id)


@router.get("/runs", response_model=list[dict[str, Any]])
async def list_runs(identity: IdentityDep, limit: int = 50) -> list[dict[str, Any]]:
    identity.require(Role.REVIEWER, Role.L1)
    async with get_sessionmaker()() as session:
        rows = list(await session.scalars(select(RunRow).order_by(RunRow.started_at.desc()).limit(min(limit, 200))))
    return [
        {
            "run_id": r.run_id,
            "ticket_id": r.ticket_id,
            "status": r.status,
            "mode": r.mode,
            "purpose": r.purpose,
            "started_at": r.started_at.isoformat(),
            "cost_usd": round(r.total_cost_usd, 4) if identity.role == Role.REVIEWER else None,
            "replayed": r.replayed,
            "outcome": (r.outcome or {}).get("kind", ""),
        }
        for r in rows
    ]


@router.get("/stats", response_model=dict[str, Any])
async def stats(identity: IdentityDep, runner: RunnerDep) -> dict[str, Any]:
    identity.require(Role.REVIEWER)
    async with get_sessionmaker()() as session:
        result = await run_stats(session, get_settings().max_spend_usd)
    return result | {
        "assistant": runner.gateway.health(),
        "llm_mode": runner.gateway.mode,
        "keyword_search_only": bool(embedding_load_error()),
    }


@router.get("/stats/tickets", response_model=dict[str, Any])
async def stats_tickets(identity: IdentityDep, purpose: str | None = None) -> dict[str, Any]:
    identity.require(Role.REVIEWER)
    async with get_sessionmaker()() as session:
        return await ticket_numbers(session, purpose)


@router.get("/stats/value", response_model=dict[str, Any])
async def stats_value(identity: IdentityDep) -> dict[str, Any]:
    """The numbers for one ticket and the comparison with the manual process, as make stats writes them."""
    identity.require(Role.REVIEWER)
    async with get_sessionmaker()() as session:
        return await stats_bundle(session, get_settings().config_dir / "value_assumptions.yaml")


def scorecard_view(row: ScorecardRunRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "name": row.name,
        "status": row.status,
        "started_at": row.started_at.isoformat(),
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "settings": row.settings,
        "metrics": row.metrics,
    }


@router.get("/scorecards", response_model=list[dict[str, Any]])
async def scorecards(identity: IdentityDep) -> list[dict[str, Any]]:
    identity.require(Role.REVIEWER)
    async with get_sessionmaker()() as session:
        rows = list(await session.scalars(select(ScorecardRunRow).order_by(ScorecardRunRow.started_at.desc())))
    return [
        scorecard_view(r) | {"metrics": {"summary": r.metrics.get("summary") or r.metrics.get("totals")}} for r in rows
    ]


@router.get("/scorecards/latest", response_model=dict[str, Any] | None)
async def latest_scorecard(identity: IdentityDep) -> dict[str, Any] | None:
    identity.require(Role.REVIEWER)
    async with get_sessionmaker()() as session:
        row = await session.scalar(
            select(ScorecardRunRow)
            .where(ScorecardRunRow.kind == "scorecard")
            .order_by(ScorecardRunRow.started_at.desc())
            .limit(1)
        )
    return scorecard_view(row) if row else None


@router.get("/governance", response_model=dict[str, Any])
async def governance(identity: IdentityDep, runner: RunnerDep) -> dict[str, Any]:
    identity.require(Role.REVIEWER, Role.L1)
    versions = await runner.version_stamp()
    async with get_sessionmaker()() as session:
        return await governance_view(session, runner.config, get_settings(), versions)


@router.post("/governance/policies/{policy_id}/status", response_model=Accepted)
async def set_policy_status(policy_id: str, body: PolicyStatus, identity: IdentityDep) -> Accepted:
    """Suspend or activate an automation policy. While it is suspended the agent offers no fix."""
    identity.require(Role.REVIEWER)
    async with get_sessionmaker()() as session:
        row = await session.get(AutomationPolicyRow, policy_id)
        if row is None:
            raise NotFoundError(f"There is no policy {policy_id}.")
        before = row.status
        await session.execute(
            update(AutomationPolicyRow).where(AutomationPolicyRow.policy_id == policy_id).values(status=body.status)
        )
        await audit(
            session,
            category="governance",
            kind="policy_status",
            actor_role=identity.role.value,
            detail={"policy_id": policy_id, "before": before, "after": body.status},
        )
        await session.commit()
    return Accepted()
