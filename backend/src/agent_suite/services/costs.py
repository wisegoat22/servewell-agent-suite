"""Token costs in US dollars, from the prices in configs/steps.yaml, the spend ledger and the spending cap checks."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agent_suite.core.step_config import StepConfig
from agent_suite.db.models import SpendLedgerRow, SpendTotalRow

_MILLION = 1_000_000


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )


def cost_usd(config: StepConfig, model: str, usage: Usage) -> float:
    price = config.price(model)
    return (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_read_tokens * price.cache_read
        + usage.cache_write_tokens * price.cache_write
    ) / _MILLION


def worst_case_usd(config: StepConfig, model: str, prompt_tokens: int, max_output_tokens: int) -> float:
    """The most one call can cost: its whole prompt written to the cache and its full output limit."""
    price = config.price(model)
    return (prompt_tokens * max(price.input, price.cache_write) + max_output_tokens * price.output) / _MILLION


async def record_spend(
    session: AsyncSession, *, purpose: str, run_id: str | None, model: str, usage: Usage, cost: float
) -> None:
    """One ledger row for the call and the running total of its purpose. Both go into the caller's transaction, so
    the total always equals the ledger."""
    session.add(
        SpendLedgerRow(
            purpose=purpose,
            run_id=run_id,
            model=model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cache_write_tokens=usage.cache_write_tokens,
            cost_usd=cost,
        )
    )
    row = insert(SpendTotalRow).values(purpose=purpose, cost_usd=cost)
    await session.execute(
        row.on_conflict_do_update(
            index_elements=[SpendTotalRow.purpose],
            set_={"cost_usd": SpendTotalRow.cost_usd + row.excluded.cost_usd},
        )
    )


async def total_spend(session: AsyncSession) -> float:
    return float(await session.scalar(select(func.coalesce(func.sum(SpendTotalRow.cost_usd), 0.0))) or 0.0)


async def spend_by_purpose(session: AsyncSession) -> dict[str, float]:
    rows = await session.execute(select(SpendTotalRow.purpose, SpendTotalRow.cost_usd))
    return {purpose: round(float(total or 0.0), 4) for purpose, total in rows.all()}
