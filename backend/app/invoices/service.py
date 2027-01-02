from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.extraction.schemas import (
    ExtractedInvoiceProposal,
    InvoiceHeader,
    InvoiceLineItem,
    InvoiceTotals,
)
from app.grounding.schemas import (
    DocumentGroundingResultData,
    FieldGroundingResult,
    GroundingSummary,
)
from app.invoices.money import decimal_to_paise
from app.invoices.schemas import InvoiceLineCorrectionItem
from app.models.document import DocumentGroundingResult
from app.models.invoice import Invoice, InvoiceCorrection, InvoiceDecision, InvoiceLine
from app.storage.base import StorageBackend, StorageError
from app.validation.engine import validate_invoice_proposal


class InvoiceNotFoundError(Exception):
    """Raised when an invoice does not exist in the current organization."""


class OptimisticLockConflictError(Exception):
    """Raised when expected_version does not match the persisted invoice version."""


class InvoiceFinalizedError(Exception):
    """Raised when attempting to edit or decide an already-finalized invoice."""


class NoOpCorrectionError(Exception):
    """Raised when a correction request produces no actual field or line-item changes."""


class InvoiceNotApprovableError(Exception):
    """Raised when an invoice fails deterministic approval eligibility checks."""


class GroundingArtifactNotFoundError(Exception):
    """Raised when the grounding record or its stored artifact is unavailable."""


class GroundingArtifactInvalidError(Exception):
    """Raised when the stored grounding artifact fails versioned schema validation."""


_PAISE_FIELD_MAP: dict[str, str] = {
    "taxable_total": "taxable_total_paise",
    "cgst_total": "cgst_total_paise",
    "sgst_total": "sgst_total_paise",
    "igst_total": "igst_total_paise",
    "cess_total": "cess_total_paise",
    "round_off": "round_off_paise",
    "grand_total": "grand_total_paise",
}

_HEADER_FIELD_MAP: dict[str, str] = {
    "supplier_name": "header.supplier_name",
    "supplier_gstin": "header.supplier_gstin",
    "buyer_name": "header.buyer_name",
    "buyer_gstin": "header.buyer_gstin",
    "invoice_number": "header.invoice_number",
    "invoice_date": "header.invoice_date",
    "place_of_supply": "header.place_of_supply",
    "currency": "totals.currency",
}


def _paise_to_decimal(paise: int | None) -> Decimal | None:
    if paise is None:
        return None
    return Decimal(paise) / Decimal("100")


def _serialize_audit_value(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, Decimal):
        return str(val)
    return val


def _line_snapshot(line: InvoiceLine) -> dict[str, Any]:
    return {
        "line_number": line.line_number,
        "description": line.description,
        "hsn_sac_code": line.hsn_sac_code,
        "quantity": str(line.quantity) if line.quantity is not None else None,
        "unit": line.unit,
        "rate_paise": line.rate_paise,
        "taxable_value_paise": line.taxable_value_paise,
        "tax_rate": str(line.tax_rate) if line.tax_rate is not None else None,
        "cgst_amount_paise": line.cgst_amount_paise,
        "sgst_amount_paise": line.sgst_amount_paise,
        "igst_amount_paise": line.igst_amount_paise,
        "cess_amount_paise": line.cess_amount_paise,
    }


def _item_snapshot(line_number: int, item: InvoiceLineCorrectionItem) -> dict[str, Any]:
    return {
        "line_number": line_number,
        "description": item.description,
        "hsn_sac_code": item.hsn_sac_code,
        "quantity": str(item.quantity) if item.quantity is not None else None,
        "unit": item.unit,
        "rate_paise": decimal_to_paise(item.rate),
        "taxable_value_paise": decimal_to_paise(item.taxable_value),
        "tax_rate": str(item.tax_rate) if item.tax_rate is not None else None,
        "cgst_amount_paise": decimal_to_paise(item.cgst_amount),
        "sgst_amount_paise": decimal_to_paise(item.sgst_amount),
        "igst_amount_paise": decimal_to_paise(item.igst_amount),
        "cess_amount_paise": decimal_to_paise(item.cess_amount),
    }


def list_invoices(
    session: Session,
    *,
    org_id: uuid.UUID,
    client_id: uuid.UUID | None = None,
    status_filter: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Invoice]:
    """List canonical invoices in the organization with deterministic pagination."""
    stmt = select(Invoice).where(Invoice.org_id == org_id)
    if client_id is not None:
        stmt = stmt.where(Invoice.client_id == client_id)
    if status_filter is not None:
        stmt = stmt.where(Invoice.status == status_filter)
    stmt = stmt.order_by(Invoice.created_at.desc(), Invoice.id.asc()).limit(limit).offset(offset)
    return list(session.execute(stmt).scalars().all())


def get_invoice_detail(
    session: Session,
    *,
    org_id: uuid.UUID,
    invoice_id: uuid.UUID,
) -> tuple[Invoice, list[InvoiceLine], list[InvoiceCorrection], list[InvoiceDecision]]:
    """Retrieve a canonical invoice with lines, correction history, and decision history."""
    invoice = session.execute(
        select(Invoice).where(Invoice.org_id == org_id, Invoice.id == invoice_id)
    ).scalar_one_or_none()
    if invoice is None:
        raise InvoiceNotFoundError("Invoice not found.")

    lines = list(
        session.execute(
            select(InvoiceLine)
            .where(InvoiceLine.org_id == org_id, InvoiceLine.invoice_id == invoice.id)
            .order_by(InvoiceLine.line_number.asc())
        )
        .scalars()
        .all()
    )
    corrections = list(
        session.execute(
            select(InvoiceCorrection)
            .where(
                InvoiceCorrection.org_id == org_id,
                InvoiceCorrection.invoice_id == invoice.id,
            )
            .order_by(InvoiceCorrection.new_version.asc(), InvoiceCorrection.created_at.asc())
        )
        .scalars()
        .all()
    )
    decisions = list(
        session.execute(
            select(InvoiceDecision)
            .where(
                InvoiceDecision.org_id == org_id,
                InvoiceDecision.invoice_id == invoice.id,
            )
            .order_by(InvoiceDecision.new_version.asc(), InvoiceDecision.created_at.asc())
        )
        .scalars()
        .all()
    )
    return invoice, lines, corrections, decisions


def _build_revalidation_proposal(
    invoice: Invoice,
    lines: list[InvoiceLine],
) -> ExtractedInvoiceProposal:
    return ExtractedInvoiceProposal(
        header=InvoiceHeader(
            supplier_name=invoice.supplier_name,
            supplier_gstin=invoice.supplier_gstin,
            buyer_name=invoice.buyer_name,
            buyer_gstin=invoice.buyer_gstin,
            invoice_number=invoice.invoice_number,
            invoice_date=invoice.invoice_date,
            place_of_supply=invoice.place_of_supply,
        ),
        line_items=[
            InvoiceLineItem(
                description=ln.description,
                hsn_sac_code=ln.hsn_sac_code,
                quantity=ln.quantity,
                unit=ln.unit,
                rate=_paise_to_decimal(ln.rate_paise),
                taxable_value=_paise_to_decimal(ln.taxable_value_paise),
                tax_rate=ln.tax_rate,
                cgst_amount=_paise_to_decimal(ln.cgst_amount_paise),
                sgst_amount=_paise_to_decimal(ln.sgst_amount_paise),
                igst_amount=_paise_to_decimal(ln.igst_amount_paise),
                cess_amount=_paise_to_decimal(ln.cess_amount_paise),
            )
            for ln in lines
        ],
        totals=InvoiceTotals(
            taxable_total=_paise_to_decimal(invoice.taxable_total_paise),
            cgst_total=_paise_to_decimal(invoice.cgst_total_paise),
            sgst_total=_paise_to_decimal(invoice.sgst_total_paise),
            igst_total=_paise_to_decimal(invoice.igst_total_paise),
            cess_total=_paise_to_decimal(invoice.cess_total_paise),
            round_off=_paise_to_decimal(invoice.round_off_paise),
            grand_total=_paise_to_decimal(invoice.grand_total_paise),
            currency=invoice.currency,
        ),
    )


def _build_manual_aware_grounding(
    session: Session,
    *,
    invoice: Invoice,
    modified_field_paths: set[str],
    lines_replaced: bool,
    storage: StorageBackend | None,
) -> DocumentGroundingResultData:
    """Load original grounding and strip OCR evidence from any manually modified fields.

    Never fabricates grounding evidence for manually entered or edited values.
    """
    base_fields: list[FieldGroundingResult] = []
    preproc_version = "1.0"
    extract_version = "1.0"

    if storage is not None:
        ground_row = session.execute(
            select(DocumentGroundingResult).where(
                DocumentGroundingResult.org_id == invoice.org_id,
                DocumentGroundingResult.id == invoice.grounding_result_id,
            )
        ).scalar_one_or_none()
        if ground_row is not None and storage.exists(ground_row.artifact_storage_key):
            with storage.open_read(ground_row.artifact_storage_key) as stream:
                orig = DocumentGroundingResultData.model_validate_json(stream.read())
                base_fields = orig.fields
                preproc_version = orig.preprocessing_schema_version
                extract_version = orig.extraction_schema_version

    filtered_fields: list[FieldGroundingResult] = []
    for f in base_fields:
        is_modified_line = lines_replaced and f.field_path.startswith("line_items[")
        if f.field_path in modified_field_paths or is_modified_line:
            filtered_fields.append(
                FieldGroundingResult(
                    field_path=f.field_path,
                    proposed_value=f.proposed_value,
                    status="ungrounded",
                    match_method="none",
                )
            )
        else:
            filtered_fields.append(f)

    return DocumentGroundingResultData(
        document_id=invoice.document_id,
        extraction_schema_version=extract_version,
        preprocessing_schema_version=preproc_version,
        fields=filtered_fields,
        summary=GroundingSummary(
            total_fields=len(filtered_fields),
            grounded_count=sum(1 for f in filtered_fields if f.status == "grounded"),
            ambiguous_count=sum(1 for f in filtered_fields if f.status == "ambiguous"),
            ungrounded_count=sum(1 for f in filtered_fields if f.status == "ungrounded"),
            missing_count=sum(1 for f in filtered_fields if f.status == "missing"),
        ),
    )


def correct_invoice(
    session: Session,
    *,
    org_id: uuid.UUID,
    invoice_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    expected_version: int,
    updates: dict[str, Any],
    line_items: list[InvoiceLineCorrectionItem] | None,
    storage: StorageBackend | None = None,
) -> tuple[Invoice, list[InvoiceLine], list[InvoiceCorrection], list[InvoiceDecision]]:
    """Apply optimistically locked corrections, record audit history, and revalidate."""
    invoice = session.execute(
        select(Invoice).where(Invoice.org_id == org_id, Invoice.id == invoice_id).with_for_update()
    ).scalar_one_or_none()
    if invoice is None:
        raise InvoiceNotFoundError("Invoice not found.")
    if invoice.status in {"approved", "rejected"}:
        raise InvoiceFinalizedError(
            f"Cannot modify finalized invoice in status {invoice.status!r}."
        )
    if invoice.version != expected_version:
        raise OptimisticLockConflictError(
            f"Version conflict: expected {expected_version}, current is {invoice.version}."
        )

    field_changes: list[dict[str, Any]] = []
    modified_paths: set[str] = set()

    for req_field, new_raw in updates.items():
        if req_field in _HEADER_FIELD_MAP:
            old_val = getattr(invoice, req_field)
            if old_val != new_raw:
                field_path = _HEADER_FIELD_MAP[req_field]
                field_changes.append(
                    {
                        "field_path": field_path,
                        "previous_value": _serialize_audit_value(old_val),
                        "new_value": _serialize_audit_value(new_raw),
                    }
                )
                setattr(invoice, req_field, new_raw)
                modified_paths.add(field_path)
        elif req_field in _PAISE_FIELD_MAP:
            col_name = _PAISE_FIELD_MAP[req_field]
            old_paise = getattr(invoice, col_name)
            new_paise = decimal_to_paise(new_raw)
            if old_paise != new_paise:
                field_path = f"totals.{req_field}"
                field_changes.append(
                    {
                        "field_path": field_path,
                        "previous_value": old_paise,
                        "new_value": new_paise,
                    }
                )
                setattr(invoice, col_name, new_paise)
                modified_paths.add(field_path)

    existing_lines = list(
        session.execute(
            select(InvoiceLine)
            .where(InvoiceLine.org_id == org_id, InvoiceLine.invoice_id == invoice.id)
            .order_by(InvoiceLine.line_number.asc())
        )
        .scalars()
        .all()
    )

    line_changes: list[dict[str, Any]] = []
    lines_replaced = False
    active_lines = existing_lines

    if line_items is not None:
        old_snaps = [_line_snapshot(ln) for ln in existing_lines]
        new_snaps = [_item_snapshot(idx, item) for idx, item in enumerate(line_items, start=1)]
        if old_snaps != new_snaps:
            lines_replaced = True
            max_len = max(len(old_snaps), len(new_snaps))
            for idx in range(max_len):
                old_s = old_snaps[idx] if idx < len(old_snaps) else None
                new_s = new_snaps[idx] if idx < len(new_snaps) else None
                if old_s == new_s:
                    continue
                if old_s is None:
                    action = "added"
                elif new_s is None:
                    action = "removed"
                else:
                    action = "updated"
                line_changes.append(
                    {
                        "action": action,
                        "line_number": idx + 1,
                        "previous": old_s,
                        "new": new_s,
                    }
                )

            session.execute(
                delete(InvoiceLine).where(
                    InvoiceLine.org_id == org_id,
                    InvoiceLine.invoice_id == invoice.id,
                )
            )
            now_lines = datetime.now(UTC)
            replaced: list[InvoiceLine] = []
            for idx, item in enumerate(line_items, start=1):
                new_line = InvoiceLine(
                    id=uuid.uuid4(),
                    org_id=org_id,
                    invoice_id=invoice.id,
                    line_number=idx,
                    description=item.description,
                    hsn_sac_code=item.hsn_sac_code,
                    quantity=item.quantity,
                    unit=item.unit,
                    rate_paise=decimal_to_paise(item.rate),
                    taxable_value_paise=decimal_to_paise(item.taxable_value),
                    tax_rate=item.tax_rate,
                    cgst_amount_paise=decimal_to_paise(item.cgst_amount),
                    sgst_amount_paise=decimal_to_paise(item.sgst_amount),
                    igst_amount_paise=decimal_to_paise(item.igst_amount),
                    cess_amount_paise=decimal_to_paise(item.cess_amount),
                    created_at=now_lines,
                )
                session.add(new_line)
                replaced.append(new_line)
            active_lines = replaced

    if not field_changes and not line_changes:
        raise NoOpCorrectionError("Correction request contains no changes.")

    now = datetime.now(UTC)
    prev_version = invoice.version
    new_version = prev_version + 1

    prior_corrections = list(
        session.execute(
            select(InvoiceCorrection).where(
                InvoiceCorrection.org_id == org_id,
                InvoiceCorrection.invoice_id == invoice.id,
            )
        )
        .scalars()
        .all()
    )
    cumulative_modified_paths = set(modified_paths)
    cumulative_lines_replaced = lines_replaced
    for prior in prior_corrections:
        for ch in prior.field_changes:
            fp = ch.get("field_path")
            if isinstance(fp, str):
                cumulative_modified_paths.add(fp)
        if prior.line_changes:
            cumulative_lines_replaced = True

    proposal = _build_revalidation_proposal(invoice, active_lines)
    grounding = _build_manual_aware_grounding(
        session,
        invoice=invoice,
        modified_field_paths=cumulative_modified_paths,
        lines_replaced=cumulative_lines_replaced,
        storage=storage,
    )
    revalidation = validate_invoice_proposal(proposal, grounding)

    invoice.version = new_version
    invoice.has_manual_corrections = True
    invoice.validation_status = revalidation.summary.overall_status
    invoice.latest_revalidation_findings = [
        f.model_dump(mode="json") for f in revalidation.findings
    ]
    invoice.revalidated_at = now
    invoice.revalidated_version = new_version
    invoice.updated_at = now

    # Manually corrected data must never claim AI auto-approval eligibility.
    if revalidation.summary.overall_status == "invalid":
        invoice.routing_outcome = "incomplete_or_high_risk"
        invoice.status = "high_risk_review"
    else:
        invoice.routing_outcome = "manual_review_required"
        invoice.status = "needs_review"

    audit_row = InvoiceCorrection(
        id=uuid.uuid4(),
        org_id=org_id,
        invoice_id=invoice.id,
        corrected_by=actor_user_id,
        previous_version=prev_version,
        new_version=new_version,
        field_changes=field_changes,
        line_changes=line_changes,
        revalidation_status=revalidation.summary.overall_status,
        created_at=now,
    )
    session.add(audit_row)
    session.flush()

    corrections = list(
        session.execute(
            select(InvoiceCorrection)
            .where(
                InvoiceCorrection.org_id == org_id,
                InvoiceCorrection.invoice_id == invoice.id,
            )
            .order_by(InvoiceCorrection.new_version.asc(), InvoiceCorrection.created_at.asc())
        )
        .scalars()
        .all()
    )
    decisions = list(
        session.execute(
            select(InvoiceDecision)
            .where(
                InvoiceDecision.org_id == org_id,
                InvoiceDecision.invoice_id == invoice.id,
            )
            .order_by(InvoiceDecision.new_version.asc(), InvoiceDecision.created_at.asc())
        )
        .scalars()
        .all()
    )
    return invoice, active_lines, corrections, decisions


def _load_invoice_for_decision(
    session: Session,
    *,
    org_id: uuid.UUID,
    invoice_id: uuid.UUID,
    expected_version: int,
) -> Invoice:
    invoice = session.execute(
        select(Invoice).where(Invoice.org_id == org_id, Invoice.id == invoice_id).with_for_update()
    ).scalar_one_or_none()
    if invoice is None:
        raise InvoiceNotFoundError("Invoice not found.")
    if invoice.status in {"approved", "rejected"}:
        raise InvoiceFinalizedError(f"Invoice is already finalized in status {invoice.status!r}.")
    if invoice.version != expected_version:
        raise OptimisticLockConflictError(
            f"Version conflict: expected {expected_version}, current is {invoice.version}."
        )
    return invoice


def approve_invoice(
    session: Session,
    *,
    org_id: uuid.UUID,
    invoice_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    expected_version: int,
) -> tuple[Invoice, list[InvoiceLine], list[InvoiceCorrection], list[InvoiceDecision]]:
    """Explicitly approve a canonical invoice after deterministic eligibility checks."""
    invoice = _load_invoice_for_decision(
        session,
        org_id=org_id,
        invoice_id=invoice_id,
        expected_version=expected_version,
    )

    lines = list(
        session.execute(
            select(InvoiceLine)
            .where(InvoiceLine.org_id == org_id, InvoiceLine.invoice_id == invoice.id)
            .order_by(InvoiceLine.line_number.asc())
        )
        .scalars()
        .all()
    )

    # Sufficient canonical data checks.
    missing_fields: list[str] = []
    if not invoice.supplier_name or not invoice.supplier_name.strip():
        missing_fields.append("supplier_name")
    if not invoice.invoice_number or not invoice.invoice_number.strip():
        missing_fields.append("invoice_number")
    if invoice.invoice_date is None:
        missing_fields.append("invoice_date")
    if invoice.grand_total_paise is None:
        missing_fields.append("grand_total_paise")
    if not lines:
        missing_fields.append("line_items")
    if missing_fields:
        raise InvoiceNotApprovableError(
            f"Invoice lacks required data for approval: {', '.join(missing_fields)}."
        )

    # Manual corrections must have current-version revalidation.
    if invoice.has_manual_corrections and (
        invoice.revalidated_version != invoice.version or invoice.revalidated_at is None
    ):
        raise InvoiceNotApprovableError(
            "Manually corrected invoice requires current-version revalidation before approval."
        )

    # Latest validation state must not contain blocking errors.
    if invoice.validation_status == "invalid":
        raise InvoiceNotApprovableError(
            "Invoice cannot be approved while validation_status is 'invalid'."
        )
    if invoice.latest_revalidation_findings is not None:
        blocking = [
            f
            for f in invoice.latest_revalidation_findings
            if f.get("status") == "failed" and f.get("severity") == "error"
        ]
        if blocking:
            raise InvoiceNotApprovableError(
                "Invoice cannot be approved while revalidation findings contain errors."
            )

    now = datetime.now(UTC)
    prev_version = invoice.version
    new_version = prev_version + 1

    invoice.status = "approved"
    invoice.approved_by = actor_user_id
    invoice.approved_at = now
    invoice.version = new_version
    invoice.updated_at = now

    decision_row = InvoiceDecision(
        id=uuid.uuid4(),
        org_id=org_id,
        invoice_id=invoice.id,
        decision="approved",
        decided_by=actor_user_id,
        previous_version=prev_version,
        new_version=new_version,
        reason=None,
        created_at=now,
    )
    session.add(decision_row)
    session.flush()

    _, _, corrections, decisions = get_invoice_detail(
        session,
        org_id=org_id,
        invoice_id=invoice.id,
    )
    return invoice, lines, corrections, decisions


def reject_invoice(
    session: Session,
    *,
    org_id: uuid.UUID,
    invoice_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    expected_version: int,
    reason: str,
) -> tuple[Invoice, list[InvoiceLine], list[InvoiceCorrection], list[InvoiceDecision]]:
    """Explicitly reject a canonical invoice and record an append-only decision."""
    cleaned_reason = reason.strip()
    if len(cleaned_reason) < 3:
        raise ValueError("Rejection reason must contain at least 3 non-whitespace characters.")

    invoice = _load_invoice_for_decision(
        session,
        org_id=org_id,
        invoice_id=invoice_id,
        expected_version=expected_version,
    )

    now = datetime.now(UTC)
    prev_version = invoice.version
    new_version = prev_version + 1

    invoice.status = "rejected"
    invoice.rejected_by = actor_user_id
    invoice.rejected_at = now
    invoice.rejection_reason = cleaned_reason
    invoice.version = new_version
    invoice.updated_at = now

    decision_row = InvoiceDecision(
        id=uuid.uuid4(),
        org_id=org_id,
        invoice_id=invoice.id,
        decision="rejected",
        decided_by=actor_user_id,
        previous_version=prev_version,
        new_version=new_version,
        reason=cleaned_reason,
        created_at=now,
    )
    session.add(decision_row)
    session.flush()

    _, lines, corrections, decisions = get_invoice_detail(
        session,
        org_id=org_id,
        invoice_id=invoice.id,
    )
    return invoice, lines, corrections, decisions


def get_invoice_grounding(
    session: Session,
    *,
    org_id: uuid.UUID,
    invoice_id: uuid.UUID,
    storage: StorageBackend,
) -> tuple[Invoice, DocumentGroundingResult, DocumentGroundingResultData]:
    """Load and schema-validate the persisted grounding evidence artifact for an invoice."""
    invoice = session.execute(
        select(Invoice).where(Invoice.org_id == org_id, Invoice.id == invoice_id)
    ).scalar_one_or_none()
    if invoice is None:
        raise InvoiceNotFoundError("Invoice not found.")

    grounding_row = session.execute(
        select(DocumentGroundingResult).where(
            DocumentGroundingResult.org_id == org_id,
            DocumentGroundingResult.id == invoice.grounding_result_id,
        )
    ).scalar_one_or_none()
    if grounding_row is None:
        raise GroundingArtifactNotFoundError("Grounding result reference not found.")

    try:
        with storage.open_read(grounding_row.artifact_storage_key) as stream:
            raw_bytes = stream.read()
    except StorageError as exc:
        raise GroundingArtifactNotFoundError("Grounding evidence artifact is unavailable.") from exc

    try:
        artifact = DocumentGroundingResultData.model_validate_json(raw_bytes)
    except (ValidationError, ValueError) as exc:
        raise GroundingArtifactInvalidError(
            "Stored grounding artifact failed schema validation."
        ) from exc

    if artifact.document_id != invoice.document_id:
        raise GroundingArtifactInvalidError(
            "Stored grounding artifact document_id does not match invoice."
        )

    return invoice, grounding_row, artifact
