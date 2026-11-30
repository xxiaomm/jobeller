"""Store structured country and workplace fields from job sources."""
from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("jobs", sa.Column("country_code", sa.String(2), nullable=True))
    op.add_column("jobs", sa.Column("workplace_type", sa.String(7), nullable=True))


def downgrade():
    op.drop_column("jobs", "workplace_type")
    op.drop_column("jobs", "country_code")
