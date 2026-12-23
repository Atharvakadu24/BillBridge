"""Create clients table with forced RLS and least-privilege runtime grants.

Revision ID: 0007_create_clients_table
Revises: 0006_list_user_organizations
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0007_create_clients_table"
down_revision: str | None = "0006_list_user_organizations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    op.create_table(
        "clients",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("gstin", sa.String(length=15), nullable=True),
        sa.Column("state_code", sa.CHAR(length=2), nullable=True),
        sa.Column(
            "ledger_mapping",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("length(btrim(name)) > 0", name=op.f("ck_clients_name_not_blank")),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f("fk_clients_org_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_clients")),
        sa.UniqueConstraint("org_id", "id", name="uq_clients_org_id_id"),
    )
    op.create_index("ix_clients_org_id", "clients", ["org_id"], unique=False)
    op.create_index(
        "uq_clients_org_id_lower_name",
        "clients",
        ["org_id", sa.text("lower(btrim(name))")],
        unique=True,
    )

    op.execute("ALTER TABLE clients ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE clients FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY clients_tenant_isolation ON clients
        FOR ALL
        USING (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        WITH CHECK (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        """
    )

    app_role = _get_app_role_identifier()
    # No DELETE privilege: clients are archived, never hard-deleted at runtime.
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON TABLE clients TO {app_role}")


def downgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(f"REVOKE ALL PRIVILEGES ON TABLE clients FROM {app_role}")

    op.execute("DROP POLICY IF EXISTS clients_tenant_isolation ON clients")
    op.execute("ALTER TABLE clients NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE clients DISABLE ROW LEVEL SECURITY")

    op.drop_index("uq_clients_org_id_lower_name", table_name="clients")
    op.drop_index("ix_clients_org_id", table_name="clients")
    op.drop_table("clients")
