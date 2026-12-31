from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, created_at_col, uuid_pk

JOB_STATUSES: tuple[str, ...] = ("queued", "running", "succeeded", "failed", "dead")


class Document(Base):
    """Organization-scoped uploaded invoice/source document metadata."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="size_bytes_positive"),
        CheckConstraint("length(btrim(storage_key)) > 0", name="storage_key_not_blank"),
        CheckConstraint("length(btrim(original_name)) > 0", name="original_name_not_blank"),
        CheckConstraint("length(btrim(sha256)) = 64", name="sha256_length"),
        CheckConstraint("page_count IS NULL OR page_count > 0", name="page_count_positive"),
        ForeignKeyConstraint(
            ["org_id", "client_id"],
            ["clients.org_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_documents_org_client_clients",
        ),
        UniqueConstraint("org_id", "id", name="uq_documents_org_id_id"),
        Index("ix_documents_org_id", "org_id"),
        Index("ix_documents_org_client_id", "org_id", "client_id"),
        Index(
            "uq_documents_org_client_sha256_active",
            "org_id",
            "client_id",
            "sha256",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    created_at: Mapped[created_at_col]
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExtractionJob(Base):
    """Organization-scoped PostgreSQL-backed extraction job."""

    __tablename__ = "extraction_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'dead')",
            name="valid_status",
        ),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("max_attempts > 0", name="max_attempts_positive"),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            ondelete="CASCADE",
            name="fk_extraction_jobs_org_doc_documents",
        ),
        Index("ix_extraction_jobs_org_id", "org_id"),
        Index(
            "ix_extraction_jobs_queue",
            "status",
            "run_after",
            postgresql_where=text("status IN ('queued', 'failed')"),
        ),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="queued",
        server_default=text("'queued'"),
    )
    stage: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="queued",
        server_default=text("'queued'"),
    )
    attempts: Mapped[int] = mapped_column(
        Integer(),
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer(),
        nullable=False,
        default=3,
        server_default=text("3"),
    )
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text(), nullable=True)
    model_used: Mapped[str | None] = mapped_column(String(128), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[created_at_col]


class OutboxEvent(Base):
    """Transactional outbox record written atomically with domain/job mutations."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint("length(btrim(event_type)) > 0", name="event_type_not_blank"),
        Index("ix_outbox_events_org_id", "org_id"),
        Index(
            "ix_outbox_events_unpublished",
            "created_at",
            postgresql_where=text("published_at IS NULL"),
        ),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB(),
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[created_at_col]


class UploadIdempotencyKey(Base):
    """Database-backed idempotency record for per-client document uploads."""

    __tablename__ = "upload_idempotency_keys"
    __table_args__ = (
        CheckConstraint("length(btrim(idempotency_key)) > 0", name="idempotency_key_not_blank"),
        CheckConstraint("length(btrim(request_sha256)) = 64", name="request_sha256_length"),
        ForeignKeyConstraint(
            ["org_id", "client_id"],
            ["clients.org_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_upload_idem_org_client_clients",
        ),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            ondelete="CASCADE",
            name="fk_upload_idem_org_doc_documents",
        ),
        UniqueConstraint(
            "org_id",
            "client_id",
            "idempotency_key",
            name="uq_upload_idempotency_org_client_key",
        ),
        Index("ix_upload_idempotency_org_id", "org_id"),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("extraction_jobs.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[created_at_col]


class DocumentPreprocessingResult(Base):
    """Metadata and storage-artifact reference for normalized document preprocessing."""

    __tablename__ = "document_preprocessing_results"
    __table_args__ = (
        CheckConstraint("page_count > 0", name="page_count_positive"),
        CheckConstraint("artifact_size_bytes > 0", name="artifact_size_bytes_positive"),
        CheckConstraint(
            "processing_path IN ('text_layer', 'ocr', 'mixed', 'empty')",
            name="valid_processing_path",
        ),
        CheckConstraint(
            "length(btrim(artifact_storage_key)) > 0",
            name="artifact_storage_key_not_blank",
        ),
        CheckConstraint("length(btrim(artifact_sha256)) = 64", name="artifact_sha256_length"),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            ondelete="CASCADE",
            name="fk_doc_preproc_org_doc_documents",
        ),
        UniqueConstraint("org_id", "document_id", name="uq_doc_preproc_org_doc"),
        Index("ix_doc_preproc_org_id", "org_id"),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    processing_path: Mapped[str] = mapped_column(String(24), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    artifact_storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    artifact_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    artifact_size_bytes: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    warnings: Mapped[list[str]] = mapped_column(
        JSONB(),
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    created_at: Mapped[created_at_col]
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class DocumentExtractionResult(Base):
    """Metadata and storage-artifact references for structured invoice extraction."""

    __tablename__ = "document_extraction_results"
    __table_args__ = (
        CheckConstraint("attempt_number > 0", name="attempt_number_positive"),
        CheckConstraint("status IN ('succeeded', 'failed')", name="valid_status"),
        CheckConstraint(
            "length(btrim(raw_artifact_storage_key)) > 0",
            name="raw_artifact_key_not_blank",
        ),
        CheckConstraint("length(btrim(raw_artifact_sha256)) = 64", name="raw_sha256_length"),
        CheckConstraint(
            "length(btrim(structured_artifact_storage_key)) > 0",
            name="structured_artifact_key_not_blank",
        ),
        CheckConstraint(
            "length(btrim(structured_artifact_sha256)) = 64",
            name="structured_sha256_length",
        ),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            ondelete="CASCADE",
            name="fk_doc_extract_org_doc_documents",
        ),
        UniqueConstraint("org_id", "document_id", name="uq_doc_extract_org_doc"),
        Index("ix_doc_extract_org_id", "org_id"),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("extraction_jobs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer(), nullable=False)
    raw_artifact_storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    raw_artifact_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    structured_artifact_storage_key: Mapped[str] = mapped_column(
        String(512), nullable=False, unique=True
    )
    structured_artifact_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    created_at: Mapped[created_at_col]
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class DocumentGroundingResult(Base):
    """Metadata and storage-artifact reference for field-level OCR grounding evidence."""

    __tablename__ = "document_grounding_results"
    __table_args__ = (
        CheckConstraint("attempt_number > 0", name="attempt_number_positive"),
        CheckConstraint("status IN ('succeeded', 'failed')", name="valid_status"),
        CheckConstraint("total_fields >= 0", name="total_fields_non_negative"),
        CheckConstraint("grounded_count >= 0", name="grounded_count_non_negative"),
        CheckConstraint("ambiguous_count >= 0", name="ambiguous_count_non_negative"),
        CheckConstraint("ungrounded_count >= 0", name="ungrounded_count_non_negative"),
        CheckConstraint("missing_count >= 0", name="missing_count_non_negative"),
        CheckConstraint(
            "length(btrim(artifact_storage_key)) > 0",
            name="artifact_key_not_blank",
        ),
        CheckConstraint("length(btrim(artifact_sha256)) = 64", name="artifact_sha256_length"),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            ondelete="CASCADE",
            name="fk_doc_ground_org_doc_documents",
        ),
        UniqueConstraint("org_id", "document_id", name="uq_doc_ground_org_doc"),
        Index("ix_doc_ground_org_id", "org_id"),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    extraction_result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_extraction_results.id", ondelete="CASCADE"),
        nullable=False,
    )
    preprocessing_result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_preprocessing_results.id", ondelete="CASCADE"),
        nullable=False,
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("extraction_jobs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    extraction_schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    preprocessing_schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer(), nullable=False)
    total_fields: Mapped[int] = mapped_column(Integer(), nullable=False)
    grounded_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    ambiguous_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    ungrounded_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    missing_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    artifact_storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    artifact_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    created_at: Mapped[created_at_col]
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class DocumentValidationResult(Base):
    """Metadata and storage-artifact reference for deterministic invoice validation."""

    __tablename__ = "document_validation_results"
    __table_args__ = (
        CheckConstraint("attempt_number > 0", name="attempt_number_positive"),
        CheckConstraint(
            "overall_status IN ('valid', 'valid_with_warnings', 'invalid')",
            name="valid_overall_status",
        ),
        CheckConstraint("total_checks >= 0", name="total_checks_non_negative"),
        CheckConstraint("passed_count >= 0", name="passed_count_non_negative"),
        CheckConstraint("failed_error_count >= 0", name="failed_error_count_non_negative"),
        CheckConstraint("failed_warning_count >= 0", name="failed_warning_count_non_negative"),
        CheckConstraint("not_evaluated_count >= 0", name="not_evaluated_count_non_negative"),
        CheckConstraint(
            "length(btrim(artifact_storage_key)) > 0",
            name="artifact_key_not_blank",
        ),
        CheckConstraint("length(btrim(artifact_sha256)) = 64", name="artifact_sha256_length"),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            ondelete="CASCADE",
            name="fk_doc_valid_org_doc_documents",
        ),
        UniqueConstraint("org_id", "document_id", name="uq_doc_valid_org_doc"),
        Index("ix_doc_valid_org_id", "org_id"),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    extraction_result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_extraction_results.id", ondelete="CASCADE"),
        nullable=False,
    )
    grounding_result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_grounding_results.id", ondelete="CASCADE"),
        nullable=False,
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("extraction_jobs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    extraction_schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    grounding_schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    overall_status: Mapped[str] = mapped_column(String(24), nullable=False)
    total_checks: Mapped[int] = mapped_column(Integer(), nullable=False)
    passed_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    failed_error_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    failed_warning_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    not_evaluated_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer(), nullable=False)
    artifact_storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    artifact_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    created_at: Mapped[created_at_col]
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class DocumentConfidenceResult(Base):
    """Metadata and storage-artifact reference for confidence scoring and review routing."""

    __tablename__ = "document_confidence_results"
    __table_args__ = (
        CheckConstraint("attempt_number > 0", name="attempt_number_positive"),
        CheckConstraint(
            "routing_outcome IN ("
            "'auto_approval_eligible', 'manual_review_required', 'incomplete_or_high_risk'"
            ")",
            name="valid_routing_outcome",
        ),
        CheckConstraint("evaluated_field_count >= 0", name="evaluated_count_non_negative"),
        CheckConstraint("missing_field_count >= 0", name="missing_count_non_negative"),
        CheckConstraint(
            "mean_field_score IS NULL OR "
            "(mean_field_score >= 0.0000 AND mean_field_score <= 1.0000)",
            name="mean_field_score_range",
        ),
        CheckConstraint(
            "min_field_score IS NULL OR (min_field_score >= 0.0000 AND min_field_score <= 1.0000)",
            name="min_field_score_range",
        ),
        CheckConstraint(
            "required_min_score IS NULL OR "
            "(required_min_score >= 0.0000 AND required_min_score <= 1.0000)",
            name="required_min_score_range",
        ),
        CheckConstraint(
            "length(btrim(artifact_storage_key)) > 0",
            name="artifact_key_not_blank",
        ),
        CheckConstraint("length(btrim(artifact_sha256)) = 64", name="artifact_sha256_length"),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            ondelete="CASCADE",
            name="fk_doc_conf_org_doc_documents",
        ),
        UniqueConstraint("org_id", "document_id", name="uq_doc_conf_org_doc"),
        Index("ix_doc_conf_org_id", "org_id"),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    extraction_result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_extraction_results.id", ondelete="CASCADE"),
        nullable=False,
    )
    grounding_result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_grounding_results.id", ondelete="CASCADE"),
        nullable=False,
    )
    validation_result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_validation_results.id", ondelete="CASCADE"),
        nullable=False,
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("extraction_jobs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    routing_policy_version: Mapped[str] = mapped_column(String(16), nullable=False)
    extraction_schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    grounding_schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    validation_schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    routing_outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    auto_approval_eligible: Mapped[bool] = mapped_column(Boolean(), nullable=False)
    evaluated_field_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    missing_field_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    mean_field_score: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=5, scale=4), nullable=True
    )
    min_field_score: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=5, scale=4), nullable=True
    )
    required_min_score: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=5, scale=4), nullable=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer(), nullable=False)
    artifact_storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    artifact_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    created_at: Mapped[created_at_col]
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
