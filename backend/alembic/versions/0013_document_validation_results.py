"""Create document_validation_results table with forced RLS.

Revision ID: 0013_doc_validation_results
Revises: 0012_doc_grounding_results
Create Date: 2026-12-31
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0013_doc_validation_results"
down_revision: str | None = "0012_doc_grounding_results"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    op.create_table(
        "document_validation_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("extraction_result_id", sa.Uuid(), nullable=False),
        sa.Column("grounding_result_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("schema_version", sa.String(length=16), nullable=False),
        sa.Column("extraction_schema_version", sa.String(length=16), nullable=False),
        sa.Column("grounding_schema_version", sa.String(length=16), nullable=False),
        sa.Column("overall_status", sa.String(length=24), nullable=False),
        sa.Column("total_checks", sa.Integer(), nullable=False),
        sa.Column("passed_count", sa.Integer(), nullable=False),
        sa.Column("failed_error_count", sa.Integer(), nullable=False),
        sa.Column("failed_warning_count", sa.Integer(), nullable=False),
        sa.Column("not_evaluated_count", sa.Integer(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("artifact_storage_key", sa.String(length=512), nullable=False),
        sa.Column("artifact_sha256", sa.CHAR(length=64), nullable=False),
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
            name=op.f("ck_document_validation_results_attempt_number_positive"),
        ),
        sa.CheckConstraint(
            "overall_status IN ('valid', 'valid_with_warnings', 'invalid')",
            name=op.f("ck_document_validation_results_valid_overall_status"),
        ),
        sa.CheckConstraint(
            "total_checks >= 0",
            name=op.f("ck_document_validation_results_total_checks_non_negative"),
        ),
        sa.CheckConstraint(
            "passed_count >= 0",
            name=op.f("ck_document_validation_results_passed_count_non_negative"),
        ),
        sa.CheckConstraint(
            "failed_error_count >= 0",
            name=op.f("ck_document_validation_results_failed_error_count_non_negative"),
        ),
        sa.CheckConstraint(
            "failed_warning_count >= 0",
            name=op.f("ck_document_validation_results_failed_warning_count_non_negative"),
        ),
        sa.CheckConstraint(
            "not_evaluated_count >= 0",
            name=op.f("ck_document_validation_results_not_evaluated_count_non_negative"),
        ),
        sa.CheckConstraint(
            "length(btrim(artifact_storage_key)) > 0",
            name=op.f("ck_document_validation_results_artifact_key_not_blank"),
        ),
        sa.CheckConstraint(
            "length(btrim(artifact_sha256)) = 64",
            name=op.f("ck_document_validation_results_artifact_sha256_length"),
        ),
        sa.ForeignKeyConstraint(
            ["extraction_result_id"],
            ["document_extraction_results.id"],
            name=op.f(
                "fk_document_validation_results_extraction_result_id_document_extraction_results"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["grounding_result_id"],
            ["document_grounding_results.id"],
            name=op.f(
                "fk_document_validation_results_grounding_result_id_document_grounding_results"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["extraction_jobs.id"],
            name=op.f("fk_document_validation_results_job_id_extraction_jobs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            name="fk_doc_valid_org_doc_documents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_validation_results")),
        sa.UniqueConstraint("org_id", "document_id", name="uq_doc_valid_org_doc"),
        sa.UniqueConstraint(
            "artifact_storage_key",
            name=op.f("uq_document_validation_results_artifact_storage_key"),
        ),
    )
    op.create_index(
        "ix_doc_valid_org_id",
        "document_validation_results",
        ["org_id"],
        unique=False,
    )

    op.execute("ALTER TABLE document_validation_results ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_validation_results FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY document_validation_results_tenant_isolation
        ON document_validation_results
        FOR ALL
        USING (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        WITH CHECK (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        """
    )

    app_role = _get_app_role_identifier()
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON TABLE document_validation_results TO {app_role}")


def downgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(f"REVOKE ALL PRIVILEGES ON TABLE document_validation_results FROM {app_role}")

    op.execute(
        "DROP POLICY IF EXISTS document_validation_results_tenant_isolation "
        "ON document_validation_results"
    )
    op.execute("ALTER TABLE document_validation_results NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_validation_results DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_doc_valid_org_id", table_name="document_validation_results")
    op.drop_table("document_validation_results")
