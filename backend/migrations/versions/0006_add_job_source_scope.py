"""add stable job source scope

Revision ID: 0006
Revises: 0005
Create Date: 2026-09-29 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("source_scope", sa.String(length=255), nullable=True))
    # The configured Greenhouse board tokens are lowercase company names today.
    # This preserves their existing sync scope while making future requests use the
    # actual board token instead of the mutable display name.
    op.execute("UPDATE jobs SET source_scope = lower(trim(company))")
    op.alter_column("jobs", "source_scope", existing_type=sa.String(length=255), nullable=False)
    op.drop_constraint("uq_job_source_external_id", "jobs", type_="unique")
    op.create_unique_constraint(
        "uq_job_source_scope_external_id",
        "jobs",
        ["source", "source_scope", "external_id"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_job_source_scope_external_id", "jobs", type_="unique")
    op.create_unique_constraint(
        "uq_job_source_external_id",
        "jobs",
        ["source", "external_id"],
    )
    op.drop_column("jobs", "source_scope")
