"""Add a durable job alert queue and worker heartbeat."""
from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "job_alerts",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("search_ids", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(100)),
        sa.Column("unsubscribed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("user_id", "job_id", name="uq_job_alert_user_job"),
    )
    op.create_index("ix_job_alert_status_next_attempt", "job_alerts", ["status", "next_attempt_at"])
    op.create_index("ix_job_alert_status_finished", "job_alerts", ["status", "finished_at"])
    op.create_table(
        "job_alert_heartbeat",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("last_polled_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("job_alert_heartbeat")
    op.drop_table("job_alerts")
