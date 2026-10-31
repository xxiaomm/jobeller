"""Allow concurrent refreshes to reuse a single successor for a fixed short window."""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("auth_sessions", sa.Column("previous_refresh_token_hash", sa.String(64)))
    op.add_column("auth_sessions", sa.Column("previous_refresh_valid_until", sa.DateTime(timezone=True)))


def downgrade():
    op.drop_column("auth_sessions", "previous_refresh_valid_until")
    op.drop_column("auth_sessions", "previous_refresh_token_hash")
