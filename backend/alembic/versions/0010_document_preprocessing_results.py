"""Create document_preprocessing_results table with forced RLS.

Revision ID: 0010_doc_preprocessing_results
Revises: 0009_job_queue_functions
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0010_doc_preprocessing_results"
down_revision: str | None = "0009_job_queue_functions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    op.create_table(
        "document_preprocessing_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("schema_version", sa.String(length=16), nullable=False),
        sa.Column("processing_path", sa.String(length=24), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("artifact_storage_key", sa.String(length=512), nullable=False),
        sa.Column("artifact_sha256", sa.CHAR(length=64), nullable=False),
        sa.Column("artifact_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column(
            "warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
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
            "page_count > 0",
            name=op.f("ck_document_preprocessing_results_page_count_positive"),
        ),
        sa.CheckConstraint(
            "artifact_size_bytes > 0",
            name=op.f("ck_document_preprocessing_results_artifact_size_bytes_positive"),
        ),
        sa.CheckConstraint(
            "processing_path IN ('text_layer', 'ocr', 'mixed', 'empty')",
            name=op.f("ck_document_preprocessing_results_valid_processing_path"),
        ),
        sa.CheckConstraint(
            "length(btrim(artifact_storage_key)) > 0",
            name=op.f("ck_document_preprocessing_results_artifact_storage_key_not_blank"),
        ),
        sa.CheckConstraint(
            "length(btrim(artifact_sha256)) = 64",
            name=op.f("ck_document_preprocessing_results_artifact_sha256_length"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            name="fk_doc_preproc_org_doc_documents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_preprocessing_results")),
        sa.UniqueConstraint("org_id", "document_id", name="uq_doc_preproc_org_doc"),
        sa.UniqueConstraint(
            "artifact_storage_key",
            name=op.f("uq_document_preprocessing_results_artifact_storage_key"),
        ),
    )
    op.create_index(
        "ix_doc_preproc_org_id",
        "document_preprocessing_results",
        ["org_id"],
        unique=False,
    )

    op.execute("ALTER TABLE document_preprocessing_results ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_preprocessing_results FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY document_preprocessing_results_tenant_isolation
        ON document_preprocessing_results
        FOR ALL
        USING (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        WITH CHECK (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        """
    )

    app_role = _get_app_role_identifier()
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE ON TABLE document_preprocessing_results TO {app_role}"
    )


def downgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(f"REVOKE ALL PRIVILEGES ON TABLE document_preprocessing_results FROM {app_role}")

    op.execute(
        "DROP POLICY IF EXISTS document_preprocessing_results_tenant_isolation "
        "ON document_preprocessing_results"
    )
    op.execute("ALTER TABLE document_preprocessing_results NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_preprocessing_results DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_doc_preproc_org_id", table_name="document_preprocessing_results")
    op.drop_table("document_preprocessing_results")
