"""Create document_extraction_results table with forced RLS.

Revision ID: 0011_doc_extraction_results
Revises: 0010_doc_preprocessing_results
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0011_doc_extraction_results"
down_revision: str | None = "0010_doc_preprocessing_results"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    op.create_table(
        "document_extraction_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("schema_version", sa.String(length=16), nullable=False),
        sa.Column("provider_name", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("raw_artifact_storage_key", sa.String(length=512), nullable=False),
        sa.Column("raw_artifact_sha256", sa.CHAR(length=64), nullable=False),
        sa.Column("structured_artifact_storage_key", sa.String(length=512), nullable=False),
        sa.Column("structured_artifact_sha256", sa.CHAR(length=64), nullable=False),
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
            "attempt_number > 0",
            name=op.f("ck_document_extraction_results_attempt_number_positive"),
        ),
        sa.CheckConstraint(
            "status IN ('succeeded', 'failed')",
            name=op.f("ck_document_extraction_results_valid_status"),
        ),
        sa.CheckConstraint(
            "length(btrim(raw_artifact_storage_key)) > 0",
            name=op.f("ck_document_extraction_results_raw_artifact_key_not_blank"),
        ),
        sa.CheckConstraint(
            "length(btrim(raw_artifact_sha256)) = 64",
            name=op.f("ck_document_extraction_results_raw_sha256_length"),
        ),
        sa.CheckConstraint(
            "length(btrim(structured_artifact_storage_key)) > 0",
            name=op.f("ck_document_extraction_results_structured_artifact_key_not_blank"),
        ),
        sa.CheckConstraint(
            "length(btrim(structured_artifact_sha256)) = 64",
            name=op.f("ck_document_extraction_results_structured_sha256_length"),
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["extraction_jobs.id"],
            name=op.f("fk_document_extraction_results_job_id_extraction_jobs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            name="fk_doc_extract_org_doc_documents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_extraction_results")),
        sa.UniqueConstraint("org_id", "document_id", name="uq_doc_extract_org_doc"),
        sa.UniqueConstraint(
            "raw_artifact_storage_key",
            name=op.f("uq_document_extraction_results_raw_artifact_storage_key"),
        ),
        sa.UniqueConstraint(
            "structured_artifact_storage_key",
            name=op.f("uq_document_extraction_results_structured_artifact_storage_key"),
        ),
    )
    op.create_index(
        "ix_doc_extract_org_id",
        "document_extraction_results",
        ["org_id"],
        unique=False,
    )

    op.execute("ALTER TABLE document_extraction_results ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_extraction_results FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY document_extraction_results_tenant_isolation
        ON document_extraction_results
        FOR ALL
        USING (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        WITH CHECK (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        """
    )

    app_role = _get_app_role_identifier()
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON TABLE document_extraction_results TO {app_role}")


def downgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(f"REVOKE ALL PRIVILEGES ON TABLE document_extraction_results FROM {app_role}")

    op.execute(
        "DROP POLICY IF EXISTS document_extraction_results_tenant_isolation "
        "ON document_extraction_results"
    )
    op.execute("ALTER TABLE document_extraction_results NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_extraction_results DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_doc_extract_org_id", table_name="document_extraction_results")
    op.drop_table("document_extraction_results")
