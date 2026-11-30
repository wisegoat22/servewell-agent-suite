"""wider scorecard kind

Revision ID: 229ccd7cf8e2
Revises: fc9eb0686689
Create Date: 2026-11-20 21:41:00.743800
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "229ccd7cf8e2"
down_revision: str | None = "fc9eb0686689"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "scorecard_runs",
        "kind",
        existing_type=sa.VARCHAR(length=16),
        type_=sa.String(length=32),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "scorecard_runs",
        "kind",
        existing_type=sa.String(length=32),
        type_=sa.VARCHAR(length=16),
        existing_nullable=False,
    )
