"""Persist snapshot evidence and per-scope integrity confirmation state."""
from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("job_sync_states") as batch:
        batch.alter_column("latest_snapshot_at", existing_type=sa.DateTime(timezone=True), nullable=True)
        for column in (
            sa.Column("latest_observed_at", sa.DateTime(timezone=True)),
            sa.Column("baseline_count", sa.Integer()),
            sa.Column("candidate_id", sa.String(36)),
            sa.Column("candidate_first_seen_at", sa.DateTime(timezone=True)),
            sa.Column("candidate_first_snapshot_at", sa.DateTime(timezone=True)),
            sa.Column("drop_threshold", sa.Float()),
            sa.Column("confirmation_interval_seconds", sa.Integer()),
        ):
            batch.add_column(column)
    op.create_table(
        "job_snapshots",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source", sa.String(50), nullable=False),
        sa.Column("source_scope", sa.String(255), nullable=False),
        sa.Column("snapshot_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("raw_count", sa.Integer(), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=False),
        sa.Column("response_hash", sa.String(64)),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("approval_reason", sa.Text()),
    )
    for field in ("source", "source_scope", "status"):
        op.create_index(f"ix_job_snapshots_{field}", "job_snapshots", [field])


def downgrade():
    op.drop_table("job_snapshots")
    # State rows that have never applied a snapshot cannot exist in the old schema.
    op.execute("DELETE FROM job_sync_states WHERE latest_snapshot_at IS NULL")
    with op.batch_alter_table("job_sync_states") as batch:
        for name in ("latest_observed_at", "baseline_count", "candidate_id", "candidate_first_seen_at",
                     "candidate_first_snapshot_at", "drop_threshold", "confirmation_interval_seconds"):
            batch.drop_column(name)
        batch.alter_column("latest_snapshot_at", existing_type=sa.DateTime(timezone=True), nullable=False)
