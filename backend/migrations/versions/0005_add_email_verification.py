"""add email verification and session version

Revision ID: 0005
Revises: 0004
Create Date: 2026-09-29 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "users",
        sa.Column("auth_version", sa.Integer(), server_default="0", nullable=False),
    )
    # Google has already verified the email address for existing Google users.
    # Password-only accounts must verify before their next successful login.
    op.execute(
        "UPDATE users SET email_verified_at = COALESCE(updated_at, created_at, now()) "
        "WHERE google_sub IS NOT NULL"
    )
    # Existing rows with both credentials may have been created by the old unsafe
    # automatic merge. Keep the verified Google identity, remove the password, and
    # revoke every access token issued before this migration.
    op.execute(
        "UPDATE users SET hashed_password = NULL, auth_version = auth_version + 1 "
        "WHERE google_sub IS NOT NULL AND hashed_password IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("users", "auth_version")
    op.drop_column("users", "email_verified_at")
