"""Persist a source suspension until a fresh snapshot is applied."""
from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("job_sync_states", sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("job_sync_states", "suspended_at")
