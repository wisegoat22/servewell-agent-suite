"""ticket status index

Revision ID: 5d1a0c7e9b34
Revises: 229ccd7cf8e2
Create Date: 2026-11-24 16:20:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "5d1a0c7e9b34"
down_revision: str | None = "229ccd7cf8e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(op.f("ix_tickets_status"), "tickets", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_tickets_status"), table_name="tickets")
