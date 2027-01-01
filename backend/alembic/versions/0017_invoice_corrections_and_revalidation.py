"""Add invoice_corrections audit table and revalidation columns on invoices.

Revision ID: 0017_invoice_corrections
Revises: 0016_canonical_invoices
Create Date: 2027-01-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0017_invoice_corrections"
down_revision: str | None = "0016_canonical_invoices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    op.add_column(
        "invoices",
        sa.Column(
            "has_manual_corrections",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "invoices",
        sa.Column(
            "latest_revalidation_findings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "invoices",
        sa.Column("revalidated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "invoices",
        sa.Column("revalidated_version", sa.Integer(), nullable=True),
    )

    op.create_table(
        "invoice_corrections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("corrected_by", sa.Uuid(), nullable=False),
        sa.Column("previous_version", sa.Integer(), nullable=False),
        sa.Column("new_version", sa.Integer(), nullable=False),
        sa.Column(
            "field_changes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "line_changes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("revalidation_status", sa.String(length=24), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "previous_version > 0",
            name=op.f("ck_invoice_corrections_previous_version_positive"),
        ),
        sa.CheckConstraint(
            "new_version > previous_version",
            name=op.f("ck_invoice_corrections_new_version_gt_previous"),
        ),
        sa.CheckConstraint(
            "revalidation_status IN ('valid', 'valid_with_warnings', 'invalid')",
            name=op.f("ck_invoice_corrections_valid_revalidation_status"),
        ),
        sa.ForeignKeyConstraint(
            ["corrected_by"],
            ["users.id"],
            name=op.f("fk_invoice_corrections_corrected_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "invoice_id"],
            ["invoices.org_id", "invoices.id"],
            name="fk_invoice_corrections_org_invoice_invoices",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoice_corrections")),
    )
    op.create_index(
        "ix_invoice_corrections_org_invoice",
        "invoice_corrections",
        ["org_id", "invoice_id"],
        unique=False,
    )

    op.execute("ALTER TABLE invoice_corrections ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE invoice_corrections FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY invoice_corrections_tenant_isolation
        ON invoice_corrections
        FOR ALL
        USING (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        WITH CHECK (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        """
    )

    app_role = _get_app_role_identifier()
    op.execute(f"GRANT SELECT, INSERT ON TABLE invoice_corrections TO {app_role}")


def downgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(f"REVOKE ALL PRIVILEGES ON TABLE invoice_corrections FROM {app_role}")

    op.execute("DROP POLICY IF EXISTS invoice_corrections_tenant_isolation ON invoice_corrections")
    op.execute("ALTER TABLE invoice_corrections NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE invoice_corrections DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_invoice_corrections_org_invoice", table_name="invoice_corrections")
    op.drop_table("invoice_corrections")

    op.drop_column("invoices", "revalidated_version")
    op.drop_column("invoices", "revalidated_at")
    op.drop_column("invoices", "latest_revalidation_findings")
    op.drop_column("invoices", "has_manual_corrections")
