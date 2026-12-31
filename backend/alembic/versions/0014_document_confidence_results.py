"""Create document_confidence_results table with forced RLS.

Revision ID: 0014_doc_confidence_results
Revises: 0013_doc_validation_results
Create Date: 2026-12-31
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0014_doc_confidence_results"
down_revision: str | None = "0013_doc_validation_results"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    op.create_table(
        "document_confidence_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("extraction_result_id", sa.Uuid(), nullable=False),
        sa.Column("grounding_result_id", sa.Uuid(), nullable=False),
        sa.Column("validation_result_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("schema_version", sa.String(length=16), nullable=False),
        sa.Column("routing_policy_version", sa.String(length=16), nullable=False),
        sa.Column("extraction_schema_version", sa.String(length=16), nullable=False),
        sa.Column("grounding_schema_version", sa.String(length=16), nullable=False),
        sa.Column("validation_schema_version", sa.String(length=16), nullable=False),
        sa.Column("routing_outcome", sa.String(length=32), nullable=False),
        sa.Column("auto_approval_eligible", sa.Boolean(), nullable=False),
        sa.Column("evaluated_field_count", sa.Integer(), nullable=False),
        sa.Column("missing_field_count", sa.Integer(), nullable=False),
        sa.Column("mean_field_score", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("min_field_score", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("required_min_score", sa.Numeric(precision=5, scale=4), nullable=True),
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
            name=op.f("ck_document_confidence_results_attempt_number_positive"),
        ),
        sa.CheckConstraint(
            "routing_outcome IN ("
            "'auto_approval_eligible', 'manual_review_required', 'incomplete_or_high_risk'"
            ")",
            name=op.f("ck_document_confidence_results_valid_routing_outcome"),
        ),
        sa.CheckConstraint(
            "evaluated_field_count >= 0",
            name=op.f("ck_document_confidence_results_evaluated_count_non_negative"),
        ),
        sa.CheckConstraint(
            "missing_field_count >= 0",
            name=op.f("ck_document_confidence_results_missing_count_non_negative"),
        ),
        sa.CheckConstraint(
            "length(btrim(artifact_storage_key)) > 0",
            name=op.f("ck_document_confidence_results_artifact_key_not_blank"),
        ),
        sa.CheckConstraint(
            "length(btrim(artifact_sha256)) = 64",
            name=op.f("ck_document_confidence_results_artifact_sha256_length"),
        ),
        sa.ForeignKeyConstraint(
            ["extraction_result_id"],
            ["document_extraction_results.id"],
            name=op.f(
                "fk_document_confidence_results_extraction_result_id_document_extraction_results"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["grounding_result_id"],
            ["document_grounding_results.id"],
            name=op.f(
                "fk_document_confidence_results_grounding_result_id_document_grounding_results"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["validation_result_id"],
            ["document_validation_results.id"],
            name=op.f(
                "fk_document_confidence_results_validation_result_id_document_validation_results"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["extraction_jobs.id"],
            name=op.f("fk_document_confidence_results_job_id_extraction_jobs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            name="fk_doc_conf_org_doc_documents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_confidence_results")),
        sa.UniqueConstraint("org_id", "document_id", name="uq_doc_conf_org_doc"),
        sa.UniqueConstraint(
            "artifact_storage_key",
            name=op.f("uq_document_confidence_results_artifact_storage_key"),
        ),
    )
    op.create_index(
        "ix_doc_conf_org_id",
        "document_confidence_results",
        ["org_id"],
        unique=False,
    )

    op.execute("ALTER TABLE document_confidence_results ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_confidence_results FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY document_confidence_results_tenant_isolation
        ON document_confidence_results
        FOR ALL
        USING (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        WITH CHECK (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
        """
    )

    app_role = _get_app_role_identifier()
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON TABLE document_confidence_results TO {app_role}")


def downgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(f"REVOKE ALL PRIVILEGES ON TABLE document_confidence_results FROM {app_role}")

    op.execute(
        "DROP POLICY IF EXISTS document_confidence_results_tenant_isolation "
        "ON document_confidence_results"
    )
    op.execute("ALTER TABLE document_confidence_results NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_confidence_results DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_doc_conf_org_id", table_name="document_confidence_results")
    op.drop_table("document_confidence_results")
