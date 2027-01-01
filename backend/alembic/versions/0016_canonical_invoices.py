"""Create canonical invoices and invoice_lines tables with forced RLS.

Revision ID: 0016_canonical_invoices
Revises: 0015_confidence_score_bounds
Create Date: 2027-01-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0016_canonical_invoices"
down_revision: str | None = "0015_confidence_score_bounds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    op.create_table(
        "invoices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("extraction_result_id", sa.Uuid(), nullable=False),
        sa.Column("grounding_result_id", sa.Uuid(), nullable=False),
        sa.Column("validation_result_id", sa.Uuid(), nullable=False),
        sa.Column("confidence_result_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("routing_outcome", sa.String(length=32), nullable=False),
        sa.Column("validation_status", sa.String(length=24), nullable=False),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("supplier_name", sa.String(length=255), nullable=True),
        sa.Column("supplier_gstin", sa.String(length=15), nullable=True),
        sa.Column("buyer_name", sa.String(length=255), nullable=True),
        sa.Column("buyer_gstin", sa.String(length=15), nullable=True),
        sa.Column("invoice_number", sa.String(length=128), nullable=True),
        sa.Column("invoice_date", sa.Date(), nullable=True),
        sa.Column("place_of_supply", sa.String(length=128), nullable=True),
        sa.Column("taxable_total_paise", sa.BigInteger(), nullable=True),
        sa.Column("cgst_total_paise", sa.BigInteger(), nullable=True),
        sa.Column("sgst_total_paise", sa.BigInteger(), nullable=True),
        sa.Column("igst_total_paise", sa.BigInteger(), nullable=True),
        sa.Column("cess_total_paise", sa.BigInteger(), nullable=True),
        sa.Column("round_off_paise", sa.BigInteger(), nullable=True),
        sa.Column("grand_total_paise", sa.BigInteger(), nullable=True),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ("
            "'auto_approval_eligible', 'needs_review', 'high_risk_review', 'approved', 'rejected'"
            ")",
            name=op.f("ck_invoices_valid_status"),
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_invoices_version_positive")),
        sa.CheckConstraint(
            "routing_outcome IN ("
            "'auto_approval_eligible', 'manual_review_required', 'incomplete_or_high_risk'"
            ")",
            name=op.f("ck_invoices_valid_routing_outcome"),
        ),
        sa.CheckConstraint(
            "validation_status IN ('valid', 'valid_with_warnings', 'invalid')",
            name=op.f("ck_invoices_valid_validation_status"),
        ),
        sa.ForeignKeyConstraint(
            ["approved_by"],
            ["users.id"],
            name=op.f("fk_invoices_approved_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["confidence_result_id"],
            ["document_confidence_results.id"],
            name=op.f("fk_invoices_confidence_result_id_document_confidence_results"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["extraction_result_id"],
            ["document_extraction_results.id"],
            name=op.f("fk_invoices_extraction_result_id_document_extraction_results"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["grounding_result_id"],
            ["document_grounding_results.id"],
            name=op.f("fk_invoices_grounding_result_id_document_grounding_results"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["validation_result_id"],
            ["document_validation_results.id"],
            name=op.f("fk_invoices_validation_result_id_document_validation_results"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "client_id"],
            ["clients.org_id", "clients.id"],
            name="fk_invoices_org_client_clients",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            name="fk_invoices_org_doc_documents",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoices")),
        sa.UniqueConstraint("org_id", "document_id", name="uq_invoices_org_doc"),
        sa.UniqueConstraint("org_id", "id", name="uq_invoices_org_id_id"),
    )
    op.create_index("ix_invoices_org_id", "invoices", ["org_id"], unique=False)
    op.create_index(
        "ix_invoices_org_client_status",
        "invoices",
        ["org_id", "client_id", "status"],
        unique=False,
    )

    op.create_table(
        "invoice_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("hsn_sac_code", sa.String(length=16), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=True),
        sa.Column("rate_paise", sa.BigInteger(), nullable=True),
        sa.Column("taxable_value_paise", sa.BigInteger(), nullable=True),
        sa.Column("tax_rate", sa.Numeric(precision=7, scale=4), nullable=True),
        sa.Column("cgst_amount_paise", sa.BigInteger(), nullable=True),
        sa.Column("sgst_amount_paise", sa.BigInteger(), nullable=True),
        sa.Column("igst_amount_paise", sa.BigInteger(), nullable=True),
        sa.Column("cess_amount_paise", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("line_number > 0", name=op.f("ck_invoice_lines_line_number_positive")),
        sa.ForeignKeyConstraint(
            ["org_id", "invoice_id"],
            ["invoices.org_id", "invoices.id"],
            name="fk_invoice_lines_org_invoice_invoices",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoice_lines")),
        sa.UniqueConstraint(
            "org_id",
            "invoice_id",
            "line_number",
            name="uq_invoice_lines_org_inv_line",
        ),
    )
    op.create_index(
        "ix_invoice_lines_org_invoice",
        "invoice_lines",
        ["org_id", "invoice_id"],
        unique=False,
    )

    for table_name in ("invoices", "invoice_lines"):
        op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table_name}_tenant_isolation
            ON {table_name}
            FOR ALL
            USING (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
            """
        )

    app_role = _get_app_role_identifier()
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON TABLE invoices TO {app_role}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE invoice_lines TO {app_role}")


def downgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(f"REVOKE ALL PRIVILEGES ON TABLE invoice_lines FROM {app_role}")
    op.execute(f"REVOKE ALL PRIVILEGES ON TABLE invoices FROM {app_role}")

    for table_name in ("invoice_lines", "invoices"):
        op.execute(f"DROP POLICY IF EXISTS {table_name}_tenant_isolation ON {table_name}")
        op.execute(f"ALTER TABLE {table_name} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_invoice_lines_org_invoice", table_name="invoice_lines")
    op.drop_table("invoice_lines")

    op.drop_index("ix_invoices_org_client_status", table_name="invoices")
    op.drop_index("ix_invoices_org_id", table_name="invoices")
    op.drop_table("invoices")
