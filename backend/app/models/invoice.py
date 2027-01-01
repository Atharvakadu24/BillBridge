from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, created_at_col, uuid_pk

INVOICE_STATUSES: tuple[str, ...] = (
    "auto_approval_eligible",
    "needs_review",
    "high_risk_review",
    "approved",
    "rejected",
)


class Invoice(Base):
    """Canonical organization-scoped invoice persisted from completed pipeline outputs."""

    __tablename__ = "invoices"
    __table_args__ = (
        CheckConstraint(
            "status IN ("
            "'auto_approval_eligible', 'needs_review', 'high_risk_review', 'approved', 'rejected'"
            ")",
            name="valid_status",
        ),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint(
            "routing_outcome IN ("
            "'auto_approval_eligible', 'manual_review_required', 'incomplete_or_high_risk'"
            ")",
            name="valid_routing_outcome",
        ),
        CheckConstraint(
            "validation_status IN ('valid', 'valid_with_warnings', 'invalid')",
            name="valid_validation_status",
        ),
        ForeignKeyConstraint(
            ["org_id", "client_id"],
            ["clients.org_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_invoices_org_client_clients",
        ),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            ondelete="RESTRICT",
            name="fk_invoices_org_doc_documents",
        ),
        UniqueConstraint("org_id", "id", name="uq_invoices_org_id_id"),
        UniqueConstraint("org_id", "document_id", name="uq_invoices_org_doc"),
        Index("ix_invoices_org_id", "org_id"),
        Index("ix_invoices_org_client_status", "org_id", "client_id", "status"),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)

    extraction_result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_extraction_results.id", ondelete="RESTRICT"),
        nullable=False,
    )
    grounding_result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_grounding_results.id", ondelete="RESTRICT"),
        nullable=False,
    )
    validation_result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_validation_results.id", ondelete="RESTRICT"),
        nullable=False,
    )
    confidence_result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_confidence_results.id", ondelete="RESTRICT"),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(
        Integer(),
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    routing_outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    validation_status: Mapped[str] = mapped_column(String(24), nullable=False)

    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    has_manual_corrections: Mapped[bool] = mapped_column(
        Boolean(),
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    latest_revalidation_findings: Mapped[list[dict[str, object]] | None] = mapped_column(
        JSONB(),
        nullable=True,
    )
    revalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revalidated_version: Mapped[int | None] = mapped_column(Integer(), nullable=True)

    supplier_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    supplier_gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    buyer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    buyer_gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    invoice_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    invoice_date: Mapped[date | None] = mapped_column(Date(), nullable=True)
    place_of_supply: Mapped[str | None] = mapped_column(String(128), nullable=True)

    taxable_total_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    cgst_total_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    sgst_total_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    igst_total_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    cess_total_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    round_off_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    grand_total_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True)

    created_at: Mapped[created_at_col]
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class InvoiceLine(Base):
    """Ordered canonical line item belonging to an organization-scoped Invoice."""

    __tablename__ = "invoice_lines"
    __table_args__ = (
        CheckConstraint("line_number > 0", name="line_number_positive"),
        ForeignKeyConstraint(
            ["org_id", "invoice_id"],
            ["invoices.org_id", "invoices.id"],
            ondelete="CASCADE",
            name="fk_invoice_lines_org_invoice_invoices",
        ),
        UniqueConstraint(
            "org_id",
            "invoice_id",
            "line_number",
            name="uq_invoice_lines_org_inv_line",
        ),
        Index("ix_invoice_lines_org_invoice", "org_id", "invoice_id"),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    line_number: Mapped[int] = mapped_column(Integer(), nullable=False)

    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    hsn_sac_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(precision=18, scale=6), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rate_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    taxable_value_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(precision=7, scale=4), nullable=True)
    cgst_amount_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    sgst_amount_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    igst_amount_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    cess_amount_paise: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)

    created_at: Mapped[created_at_col]


class InvoiceCorrection(Base):
    """Append-only audit record for accountant corrections to a canonical Invoice."""

    __tablename__ = "invoice_corrections"
    __table_args__ = (
        CheckConstraint("previous_version > 0", name="previous_version_positive"),
        CheckConstraint("new_version > previous_version", name="new_version_gt_previous"),
        CheckConstraint(
            "revalidation_status IN ('valid', 'valid_with_warnings', 'invalid')",
            name="valid_revalidation_status",
        ),
        ForeignKeyConstraint(
            ["org_id", "invoice_id"],
            ["invoices.org_id", "invoices.id"],
            ondelete="CASCADE",
            name="fk_invoice_corrections_org_invoice_invoices",
        ),
        Index("ix_invoice_corrections_org_invoice", "org_id", "invoice_id"),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    corrected_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    previous_version: Mapped[int] = mapped_column(Integer(), nullable=False)
    new_version: Mapped[int] = mapped_column(Integer(), nullable=False)
    field_changes: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB(),
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    line_changes: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB(),
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    revalidation_status: Mapped[str] = mapped_column(String(24), nullable=False)
    created_at: Mapped[created_at_col]


class InvoiceDecision(Base):
    """Append-only audit record for explicit human invoice approval or rejection."""

    __tablename__ = "invoice_decisions"
    __table_args__ = (
        CheckConstraint("decision IN ('approved', 'rejected')", name="valid_decision"),
        CheckConstraint("previous_version > 0", name="previous_version_positive"),
        CheckConstraint("new_version > previous_version", name="new_version_gt_previous"),
        CheckConstraint(
            "(decision = 'approved' AND reason IS NULL) OR "
            "(decision = 'rejected' AND reason IS NOT NULL AND length(btrim(reason)) >= 3)",
            name="reason_matches_decision",
        ),
        ForeignKeyConstraint(
            ["org_id", "invoice_id"],
            ["invoices.org_id", "invoices.id"],
            ondelete="CASCADE",
            name="fk_invoice_decisions_org_invoice_invoices",
        ),
        Index("ix_invoice_decisions_org_invoice", "org_id", "invoice_id"),
    )

    id: Mapped[uuid_pk]
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    decided_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    previous_version: Mapped[int] = mapped_column(Integer(), nullable=False)
    new_version: Mapped[int] = mapped_column(Integer(), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[created_at_col]
