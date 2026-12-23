"""Add csrf_token_hash column and non-blank CHECK constraint to sessions.

Existing pre-CSRF sessions are intentionally invalidated (deleted) during upgrade
because they do not contain CSRF token hashes.

Revision ID: 0003_session_csrf_token_hash
Revises: 0002_non_blank_credential_hashes
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_session_csrf_token_hash"
down_revision: str | None = "0002_non_blank_credential_hashes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Intentionally invalidate any legacy pre-CSRF sessions before enforcing NOT NULL.
    op.execute("DELETE FROM sessions")
    op.add_column(
        "sessions",
        sa.Column("csrf_token_hash", sa.String(length=128), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_sessions_csrf_token_hash_not_blank"),
        "sessions",
        "length(btrim(csrf_token_hash)) > 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_sessions_csrf_token_hash_not_blank"),
        "sessions",
        type_="check",
    )
    op.drop_column("sessions", "csrf_token_hash")
