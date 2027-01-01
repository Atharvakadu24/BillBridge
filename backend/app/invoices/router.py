from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authorization import TenantContext
from app.auth.dependencies import require_csrf, require_min_role
from app.auth.sessions import AuthenticatedSession
from app.invoices.schemas import (
    InvoiceCorrectionRequest,
    InvoiceCorrectionResponse,
    InvoiceDetailResponse,
    InvoiceLineResponse,
    InvoiceListResponse,
    InvoiceSummaryResponse,
)
from app.invoices.service import (
    InvoiceFinalizedError,
    InvoiceNotFoundError,
    NoOpCorrectionError,
    OptimisticLockConflictError,
    correct_invoice,
    get_invoice_detail,
    list_invoices,
)
from app.models.invoice import Invoice, InvoiceCorrection, InvoiceLine
from app.storage.base import StorageBackend

router = APIRouter(prefix="/api/v1/invoices", tags=["invoices"])


def _to_detail_response(
    invoice: Invoice,
    lines: list[InvoiceLine],
    corrections: list[InvoiceCorrection],
) -> InvoiceDetailResponse:
    base = InvoiceDetailResponse.model_validate(
        {
            "id": invoice.id,
            "org_id": invoice.org_id,
            "client_id": invoice.client_id,
            "document_id": invoice.document_id,
            "extraction_result_id": invoice.extraction_result_id,
            "grounding_result_id": invoice.grounding_result_id,
            "validation_result_id": invoice.validation_result_id,
            "confidence_result_id": invoice.confidence_result_id,
            "status": invoice.status,
            "version": invoice.version,
            "routing_outcome": invoice.routing_outcome,
            "validation_status": invoice.validation_status,
            "has_manual_corrections": invoice.has_manual_corrections,
            "revalidated_at": invoice.revalidated_at,
            "revalidated_version": invoice.revalidated_version,
            "approved_by": invoice.approved_by,
            "approved_at": invoice.approved_at,
            "supplier_name": invoice.supplier_name,
            "supplier_gstin": invoice.supplier_gstin,
            "buyer_name": invoice.buyer_name,
            "buyer_gstin": invoice.buyer_gstin,
            "invoice_number": invoice.invoice_number,
            "invoice_date": invoice.invoice_date,
            "place_of_supply": invoice.place_of_supply,
            "taxable_total_paise": invoice.taxable_total_paise,
            "cgst_total_paise": invoice.cgst_total_paise,
            "sgst_total_paise": invoice.sgst_total_paise,
            "igst_total_paise": invoice.igst_total_paise,
            "cess_total_paise": invoice.cess_total_paise,
            "round_off_paise": invoice.round_off_paise,
            "grand_total_paise": invoice.grand_total_paise,
            "currency": invoice.currency,
            "latest_revalidation_findings": invoice.latest_revalidation_findings,
            "created_at": invoice.created_at,
            "updated_at": invoice.updated_at,
            "lines": [InvoiceLineResponse.model_validate(ln) for ln in lines],
            "correction_history": [
                InvoiceCorrectionResponse.model_validate(c) for c in corrections
            ],
        }
    )
    return base


@router.get(
    "",
    response_model=InvoiceListResponse,
    status_code=status.HTTP_200_OK,
)
def list_org_invoices(
    client_id: uuid.UUID | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    tenant: TenantContext = Depends(require_min_role("viewer")),  # noqa: B008
) -> InvoiceListResponse:
    """List canonical invoices in the authorized organization."""
    try:
        invoices = list_invoices(
            tenant.session,
            org_id=tenant.org_id,
            client_id=client_id,
            status_filter=status_filter,
            limit=limit,
            offset=offset,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list invoices.",
        ) from exc
    return InvoiceListResponse(
        invoices=[InvoiceSummaryResponse.model_validate(inv) for inv in invoices],
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{invoice_id}",
    response_model=InvoiceDetailResponse,
    status_code=status.HTTP_200_OK,
)
def get_org_invoice(
    invoice_id: uuid.UUID,
    tenant: TenantContext = Depends(require_min_role("viewer")),  # noqa: B008
) -> InvoiceDetailResponse:
    """Retrieve canonical invoice details, line items, and correction history."""
    try:
        invoice, lines, corrections = get_invoice_detail(
            tenant.session,
            org_id=tenant.org_id,
            invoice_id=invoice_id,
        )
    except InvoiceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invoice not found.",
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve invoice.",
        ) from exc
    return _to_detail_response(invoice, lines, corrections)


@router.patch(
    "/{invoice_id}",
    response_model=InvoiceDetailResponse,
    status_code=status.HTTP_200_OK,
)
def patch_org_invoice(
    invoice_id: uuid.UUID,
    payload: InvoiceCorrectionRequest,
    request: Request,
    _csrf: AuthenticatedSession = Depends(require_csrf),  # noqa: B008
    tenant: TenantContext = Depends(require_min_role("accountant")),  # noqa: B008
) -> InvoiceDetailResponse:
    """Apply optimistically locked accountant corrections, audit, and revalidate."""
    updates = {
        field_name: getattr(payload, field_name)
        for field_name in payload.model_fields_set
        if field_name not in {"expected_version", "line_items"}
    }
    storage: StorageBackend | None = getattr(request.app.state, "storage_backend", None)

    try:
        invoice, lines, corrections = correct_invoice(
            tenant.session,
            org_id=tenant.org_id,
            invoice_id=invoice_id,
            actor_user_id=tenant.user_id,
            expected_version=payload.expected_version,
            updates=updates,
            line_items=payload.line_items,
            storage=storage,
        )
    except InvoiceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invoice not found.",
        ) from exc
    except (OptimisticLockConflictError, InvoiceFinalizedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except NoOpCorrectionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to apply invoice correction.",
        ) from exc

    return _to_detail_response(invoice, lines, corrections)
