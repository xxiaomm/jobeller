"""Preserve the full location of postings that list many offices."""
from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    # Location queries match substrings and do not use this B-tree index.
    op.drop_index("ix_jobs_location", table_name="jobs")
    op.alter_column("jobs", "location", existing_type=sa.String(255), type_=sa.String(2048))


def downgrade():
    # PostgreSQL rejects the change if a location would exceed the old limit.
    op.alter_column("jobs", "location", existing_type=sa.String(2048), type_=sa.String(255))
    op.create_index("ix_jobs_location", "jobs", ["location"])
