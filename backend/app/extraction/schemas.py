from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

EXTRACTION_SCHEMA_VERSION = "1.0"


_MAX_TOTAL_DIGITS = 18
_MAX_SCALE_DIGITS = 6


def _validate_decimal(value: Decimal | None) -> Decimal | None:
    """Validate finite Decimal values within 18 total digits and 6 fractional places.

    Positive exponents (e.g. ``Decimal("1e20")``) expand the integer magnitude and are
    counted against the 18-digit bound so scientific notation cannot bypass precision limits.
    """
    if value is None:
        return None
    if not value.is_finite():
        raise ValueError("Decimal value must be finite.")
    tup = value.as_tuple()
    if len(tup.digits) > _MAX_TOTAL_DIGITS:
        raise ValueError("Decimal value exceeds maximum precision of 18 digits.")
    if isinstance(tup.exponent, int):
        if tup.exponent < -_MAX_SCALE_DIGITS:
            raise ValueError("Decimal value exceeds maximum scale of 6 decimal places.")
        if len(tup.digits) + max(tup.exponent, 0) > _MAX_TOTAL_DIGITS:
            raise ValueError("Decimal value exceeds maximum integer magnitude of 18 digits.")
    return value


BoundedDecimal = Annotated[Decimal | None, AfterValidator(_validate_decimal)]


class InvoiceHeader(BaseModel):
    """Proposed invoice header fields (missing/uncertain values remain null)."""

    model_config = ConfigDict(extra="forbid")

    supplier_name: str | None = Field(default=None, max_length=255)
    supplier_gstin: str | None = Field(default=None, max_length=15)
    buyer_name: str | None = Field(default=None, max_length=255)
    buyer_gstin: str | None = Field(default=None, max_length=15)
    invoice_number: str | None = Field(default=None, max_length=128)
    invoice_date: date | None = None
    place_of_supply: str | None = Field(default=None, max_length=128)


class InvoiceLineItem(BaseModel):
    """Proposed single invoice line item."""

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


class InvoiceTotals(BaseModel):
    """Proposed invoice monetary totals."""

    model_config = ConfigDict(extra="forbid")

    taxable_total: BoundedDecimal = None
    cgst_total: BoundedDecimal = None
    sgst_total: BoundedDecimal = None
    igst_total: BoundedDecimal = None
    cess_total: BoundedDecimal = None
    round_off: BoundedDecimal = None
    grand_total: BoundedDecimal = None
    currency: str | None = Field(default=None, max_length=8)


class ExtractedInvoiceProposal(BaseModel):
    """Versioned structured invoice proposal emitted by an extraction provider."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = EXTRACTION_SCHEMA_VERSION
    header: InvoiceHeader = Field(default_factory=InvoiceHeader)
    line_items: list[InvoiceLineItem] = Field(default_factory=list, max_length=500)
    totals: InvoiceTotals = Field(default_factory=InvoiceTotals)
