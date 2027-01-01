"""Add invoice_decisions audit table and rejection metadata columns on invoices.

Revision ID: 0018_invoice_decisions
Revises: 0017_invoice_corrections
Create Date: 2027-01-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0018_invoice_decisions"
down_revision: str | None = "0017_invoice_corrections"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    op.add_column("invoices", sa.Column("rejected_by", sa.Uuid(), nullable=True))
    op.add_column(
        "invoices",
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "invoices",
        sa.Column("rejection_reason", sa.String(length=1000), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_invoices_rejected_by_users"),
        "invoices",
        "users",
        ["rejected_by"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.create_table(
        "invoice_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=False),
        sa.Column("previous_version", sa.Integer(), nullable=False),
        sa.Column("new_version", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "decision IN ('approved', 'rejected')",
            name=op.f("ck_invoice_decisions_valid_decision"),
        ),
        sa.CheckConstraint(
            "previous_version > 0",
            name=op.f("ck_invoice_decisions_previous_version_positive"),
        ),
        sa.CheckConstraint(
            "new_version > previous_version",
            name=op.f("ck_invoice_decisions_new_version_gt_previous"),
        ),
        sa.CheckConstraint(
            "(decision = 'approved' AND reason IS NULL) OR "
            "(decision = 'rejected' AND reason IS NOT NULL AND length(btrim(reason)) >= 3)",
            name=op.f("ck_invoice_decisions_reason_matches_decision"),
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"],
            ["users.id"],
            name=op.f("fk_invoice_decisions_decided_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "invoice_id"],
            ["invoices.org_id", "invoices.id"],
            name="fk_invoice_decisions_org_invoice_invoices",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoice_decisions")),
    )
    op.create_index(
        "ix_invoice_decisions_org_invoice",
        "invoice_decisions",
        ["org_id", "invoice_id"],
        unique=False,
    )

    op.execute("ALTER TABLE invoice_decisions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE invoice_decisions FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY invoice_decisions_tenant_isolation
        ON invoice_decisions
        FOR ALL
        USING (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        WITH CHECK (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        """
    )

    app_role = _get_app_role_identifier()
    op.execute(f"GRANT SELECT, INSERT ON TABLE invoice_decisions TO {app_role}")


def downgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(f"REVOKE ALL PRIVILEGES ON TABLE invoice_decisions FROM {app_role}")

    op.execute("DROP POLICY IF EXISTS invoice_decisions_tenant_isolation ON invoice_decisions")
    op.execute("ALTER TABLE invoice_decisions NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE invoice_decisions DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_invoice_decisions_org_invoice", table_name="invoice_decisions")
    op.drop_table("invoice_decisions")

    op.drop_constraint(op.f("fk_invoices_rejected_by_users"), "invoices", type_="foreignkey")
    op.drop_column("invoices", "rejection_reason")
    op.drop_column("invoices", "rejected_at")
    op.drop_column("invoices", "rejected_by")
