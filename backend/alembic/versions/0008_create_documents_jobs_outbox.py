"""Create documents, extraction_jobs, outbox_events, and upload_idempotency_keys.

Revision ID: 0008_documents_jobs_outbox
Revises: 0007_create_clients_table
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0008_documents_jobs_outbox"
down_revision: str | None = "0007_create_clients_table"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    op.create_table(
        "documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.CHAR(length=64), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_documents_size_bytes_positive")),
        sa.CheckConstraint(
            "length(btrim(storage_key)) > 0",
            name=op.f("ck_documents_storage_key_not_blank"),
        ),
        sa.CheckConstraint(
            "length(btrim(original_name)) > 0",
            name=op.f("ck_documents_original_name_not_blank"),
        ),
        sa.CheckConstraint("length(btrim(sha256)) = 64", name=op.f("ck_documents_sha256_length")),
        sa.CheckConstraint(
            "page_count IS NULL OR page_count > 0",
            name=op.f("ck_documents_page_count_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "client_id"],
            ["clients.org_id", "clients.id"],
            name="fk_documents_org_client_clients",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"],
            ["users.id"],
            name=op.f("fk_documents_uploaded_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_documents")),
        sa.UniqueConstraint("org_id", "id", name="uq_documents_org_id_id"),
        sa.UniqueConstraint("storage_key", name=op.f("uq_documents_storage_key")),
    )
    op.create_index("ix_documents_org_id", "documents", ["org_id"], unique=False)
    op.create_index(
        "ix_documents_org_client_id",
        "documents",
        ["org_id", "client_id"],
        unique=False,
    )
    op.create_index(
        "uq_documents_org_client_sha256_active",
        "documents",
        ["org_id", "client_id", "sha256"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    op.create_table(
        "extraction_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'queued'"),
            nullable=False,
        ),
        sa.Column(
            "stage",
            sa.String(length=64),
            server_default=sa.text("'queued'"),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column(
            "run_after",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.String(length=128), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("model_used", sa.String(length=128), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'dead')",
            name=op.f("ck_extraction_jobs_valid_status"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_extraction_jobs_attempts_non_negative")),
        sa.CheckConstraint(
            "max_attempts > 0",
            name=op.f("ck_extraction_jobs_max_attempts_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            name="fk_extraction_jobs_org_doc_documents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extraction_jobs")),
    )
    op.create_index("ix_extraction_jobs_org_id", "extraction_jobs", ["org_id"], unique=False)
    op.create_index(
        "ix_extraction_jobs_queue",
        "extraction_jobs",
        ["status", "run_after"],
        unique=False,
        postgresql_where=sa.text("status IN ('queued', 'failed')"),
    )

    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(btrim(event_type)) > 0",
            name=op.f("ck_outbox_events_event_type_not_blank"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f("fk_outbox_events_org_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_events")),
    )
    op.create_index("ix_outbox_events_org_id", "outbox_events", ["org_id"], unique=False)
    op.create_index(
        "ix_outbox_events_unpublished",
        "outbox_events",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("published_at IS NULL"),
    )

    op.create_table(
        "upload_idempotency_keys",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_sha256", sa.CHAR(length=64), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(btrim(idempotency_key)) > 0",
            name=op.f("ck_upload_idempotency_keys_idempotency_key_not_blank"),
        ),
        sa.CheckConstraint(
            "length(btrim(request_sha256)) = 64",
            name=op.f("ck_upload_idempotency_keys_request_sha256_length"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "client_id"],
            ["clients.org_id", "clients.id"],
            name="fk_upload_idem_org_client_clients",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            name="fk_upload_idem_org_doc_documents",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["extraction_jobs.id"],
            name=op.f("fk_upload_idempotency_keys_job_id_extraction_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_upload_idempotency_keys")),
        sa.UniqueConstraint(
            "org_id",
            "client_id",
            "idempotency_key",
            name="uq_upload_idempotency_org_client_key",
        ),
    )
    op.create_index(
        "ix_upload_idempotency_org_id",
        "upload_idempotency_keys",
        ["org_id"],
        unique=False,
    )

    for table_name in ("documents", "extraction_jobs", "outbox_events", "upload_idempotency_keys"):
        op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table_name}_tenant_isolation ON {table_name}
            FOR ALL
            USING (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
            """
        )

    app_role = _get_app_role_identifier()
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE ON TABLE "
        f"documents, extraction_jobs, outbox_events TO {app_role}"
    )
    op.execute(f"GRANT SELECT, INSERT ON TABLE upload_idempotency_keys TO {app_role}")


def downgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(
        f"REVOKE ALL PRIVILEGES ON TABLE "
        f"upload_idempotency_keys, outbox_events, extraction_jobs, documents FROM {app_role}"
    )

    for table_name in ("upload_idempotency_keys", "outbox_events", "extraction_jobs", "documents"):
        op.execute(f"DROP POLICY IF EXISTS {table_name}_tenant_isolation ON {table_name}")
        op.execute(f"ALTER TABLE {table_name} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_upload_idempotency_org_id", table_name="upload_idempotency_keys")
    op.drop_table("upload_idempotency_keys")

    op.drop_index("ix_outbox_events_unpublished", table_name="outbox_events")
    op.drop_index("ix_outbox_events_org_id", table_name="outbox_events")
    op.drop_table("outbox_events")

    op.drop_index("ix_extraction_jobs_queue", table_name="extraction_jobs")
    op.drop_index("ix_extraction_jobs_org_id", table_name="extraction_jobs")
    op.drop_table("extraction_jobs")

    op.drop_index("uq_documents_org_client_sha256_active", table_name="documents")
    op.drop_index("ix_documents_org_client_id", table_name="documents")
    op.drop_index("ix_documents_org_id", table_name="documents")
    op.drop_table("documents")
