"""spend totals

Revision ID: 8c2f41d6a97e
Revises: 5d1a0c7e9b34
Create Date: 2026-11-24 18:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8c2f41d6a97e"
down_revision: str | None = "5d1a0c7e9b34"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "spend_totals",
        sa.Column("purpose", sa.String(length=16), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("purpose"),
    )
    # What was spent before this table existed. Run it while the backend is stopped, so that no call falls in between.
    op.execute(
        "INSERT INTO spend_totals (purpose, cost_usd) SELECT purpose, sum(cost_usd) FROM spend_ledger GROUP BY purpose"
    )


def downgrade() -> None:
    op.drop_table("spend_totals")
