"""Allow different job identities to share an application URL."""
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    # PostgreSQL assigned this name to the unnamed URL constraint in 0001.
    # The source/scope/external-ID constraint remains the job identity.
    op.drop_constraint("jobs_url_key", "jobs", type_="unique")


def downgrade():
    # Fail transactionally if shared URLs exist; never delete jobs to downgrade.
    op.create_unique_constraint("jobs_url_key", "jobs", ["url"])
