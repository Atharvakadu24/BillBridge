from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.extraction.schemas import BoundedDecimal


class InvoiceLineResponse(BaseModel):
    """Canonical invoice line item returned by review APIs."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    line_number: int
    description: str | None
    hsn_sac_code: str | None
    quantity: Decimal | None
    unit: str | None
    rate_paise: int | None
    taxable_value_paise: int | None
    tax_rate: Decimal | None
    cgst_amount_paise: int | None
    sgst_amount_paise: int | None
    igst_amount_paise: int | None
    cess_amount_paise: int | None


class InvoiceCorrectionResponse(BaseModel):
    """Append-only audit record for an accountant correction."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    corrected_by: uuid.UUID
    previous_version: int
    new_version: int
    field_changes: list[dict[str, Any]]
    line_changes: list[dict[str, Any]]
    revalidation_status: str
    created_at: datetime


class InvoiceSummaryResponse(BaseModel):
    """Summary representation for paginated organization invoice listing."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    client_id: uuid.UUID
    document_id: uuid.UUID
    status: str
    version: int
    routing_outcome: str
    validation_status: str
    has_manual_corrections: bool
    supplier_name: str | None
    supplier_gstin: str | None
    invoice_number: str | None
    invoice_date: date | None
    grand_total_paise: int | None
    currency: str | None
    created_at: datetime
    updated_at: datetime


class InvoiceListResponse(BaseModel):
    """Paginated list of invoices in the current organization."""

    invoices: list[InvoiceSummaryResponse]
    limit: int
    offset: int


class InvoiceDetailResponse(BaseModel):
    """Complete canonical invoice detail with lines, pipeline links, and audit history."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    client_id: uuid.UUID
    document_id: uuid.UUID
    extraction_result_id: uuid.UUID
    grounding_result_id: uuid.UUID
    validation_result_id: uuid.UUID
    confidence_result_id: uuid.UUID
    status: str
    version: int
    routing_outcome: str
    validation_status: str
    has_manual_corrections: bool
    revalidated_at: datetime | None
    revalidated_version: int | None
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    supplier_name: str | None
    supplier_gstin: str | None
    buyer_name: str | None
    buyer_gstin: str | None
    invoice_number: str | None
    invoice_date: date | None
    place_of_supply: str | None
    taxable_total_paise: int | None
    cgst_total_paise: int | None
    sgst_total_paise: int | None
    igst_total_paise: int | None
    cess_total_paise: int | None
    round_off_paise: int | None
    grand_total_paise: int | None
    currency: str | None
    latest_revalidation_findings: list[dict[str, Any]] | None
    created_at: datetime
    updated_at: datetime
    lines: list[InvoiceLineResponse]
    correction_history: list[InvoiceCorrectionResponse]


class InvoiceLineCorrectionItem(BaseModel):
    """Canonical line item payload submitted during accountant correction."""

    model_config = ConfigDict(extra="forbid")

    description: str | None = Field(default=None, max_length=500)
    hsn_sac_code: str | None = Field(default=None, max_length=16)
    quantity: BoundedDecimal = None
    unit: str | None = Field(default=None, max_length=32)
    rate: BoundedDecimal = None
    taxable_value: BoundedDecimal = None
    tax_rate: BoundedDecimal = None
    cgst_amount: BoundedDecimal = None
    sgst_amount: BoundedDecimal = None
    igst_amount: BoundedDecimal = None
    cess_amount: BoundedDecimal = None


class InvoiceCorrectionRequest(BaseModel):
    """Optimistically locked accountant correction payload for a canonical invoice."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)

    supplier_name: str | None = Field(default=None, max_length=255)
    supplier_gstin: str | None = Field(default=None, max_length=15)
    buyer_name: str | None = Field(default=None, max_length=255)
    buyer_gstin: str | None = Field(default=None, max_length=15)
    invoice_number: str | None = Field(default=None, max_length=128)
    invoice_date: date | None = None
    place_of_supply: str | None = Field(default=None, max_length=128)

    taxable_total: BoundedDecimal = None
    cgst_total: BoundedDecimal = None
    sgst_total: BoundedDecimal = None
    igst_total: BoundedDecimal = None
    cess_total: BoundedDecimal = None
    round_off: BoundedDecimal = None
    grand_total: BoundedDecimal = None
    currency: str | None = Field(default=None, max_length=8)

    line_items: list[InvoiceLineCorrectionItem] | None = Field(default=None, max_length=500)
