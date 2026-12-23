"""Add non-blank CHECK constraints on users.password_hash and sessions.token_hash.

Revision ID: 0002_non_blank_credential_hashes
Revises: 0001_initial_identity_tenancy
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_non_blank_credential_hashes"
down_revision: str | None = "0001_initial_identity_tenancy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        op.f("ck_users_password_hash_not_blank"),
        "users",
        "length(btrim(password_hash)) > 0",
    )
    op.create_check_constraint(
        op.f("ck_sessions_token_hash_not_blank"),
        "sessions",
        "length(btrim(token_hash)) > 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_sessions_token_hash_not_blank"),
        "sessions",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_users_password_hash_not_blank"),
        "users",
        type_="check",
    )
