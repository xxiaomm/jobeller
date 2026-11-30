"""Separate a disabled board from a board waiting for its next snapshot."""
from alembic import op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("job_sync_states", sa.Column("source_disabled", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("job_sync_states", sa.Column("board_policy_revision", sa.BigInteger(), nullable=True))
    # Older releases used one timestamp for both states. Keep a suspended
    # source disabled until the current manifest explicitly re-enables it.
    op.execute("UPDATE job_sync_states SET source_disabled = TRUE WHERE suspended_at IS NOT NULL")
    # A process running the previous release cannot clear a disabled board's
    # suspension, even if its write path has not adopted the new field yet.
    op.create_check_constraint("ck_job_source_disabled_is_suspended", "job_sync_states",
                               "NOT source_disabled OR suspended_at IS NOT NULL")


def downgrade():
    op.drop_constraint("ck_job_source_disabled_is_suspended", "job_sync_states", type_="check")
    op.drop_column("job_sync_states", "board_policy_revision")
    op.drop_column("job_sync_states", "source_disabled")
