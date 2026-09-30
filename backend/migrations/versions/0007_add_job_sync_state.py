"""add job sync snapshot state

Revision ID: 0007
Revises: 0006
Create Date: 2026-09-29 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "job_sync_states",
        sa.Column("source", sa.String(length=50), nullable=False),
        sa.Column("source_scope", sa.String(length=255), nullable=False),
        sa.Column("latest_snapshot_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("source", "source_scope"),
    )


def downgrade() -> None:
    op.drop_table("job_sync_states")
