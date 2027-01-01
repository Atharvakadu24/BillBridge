from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.invoices.money import decimal_to_paise, initial_invoice_status_from_routing
from app.invoices.schemas import (
    InvoiceApproveRequest,
    InvoiceCorrectionRequest,
    InvoiceRejectRequest,
)

pytestmark = pytest.mark.unit


def test_decimal_to_paise_exact_rounding_and_null_preservation() -> None:
    assert decimal_to_paise(None) is None
    assert decimal_to_paise(Decimal("0.00")) == 0
    assert decimal_to_paise(Decimal("1180.00")) == 118000
    assert decimal_to_paise(Decimal("12.345")) == 1235
    assert decimal_to_paise(Decimal("12.344")) == 1234
    assert decimal_to_paise(Decimal("-0.45")) == -45

    with pytest.raises(ValueError, match="finite"):
        decimal_to_paise(Decimal("NaN"))


def test_initial_invoice_status_from_routing_never_approves() -> None:
    assert initial_invoice_status_from_routing("auto_approval_eligible") == (
        "auto_approval_eligible"
    )
    assert initial_invoice_status_from_routing("manual_review_required") == "needs_review"
    assert initial_invoice_status_from_routing("incomplete_or_high_risk") == "high_risk_review"

    with pytest.raises(ValueError, match="Unsupported routing_outcome"):
        initial_invoice_status_from_routing("approved")


def test_invoice_correction_request_rejects_immutable_fields_and_bad_decimals() -> None:
    with pytest.raises(ValidationError):
        InvoiceCorrectionRequest.model_validate(
            {
                "expected_version": 1,
                "org_id": "00000000-0000-0000-0000-000000000001",
            }
        )
    with pytest.raises(ValidationError):
        InvoiceCorrectionRequest.model_validate(
            {
                "expected_version": 1,
                "status": "approved",
            }
        )
    with pytest.raises(ValidationError):
        InvoiceCorrectionRequest.model_validate(
            {
                "expected_version": 0,
                "supplier_name": "Valid",
            }
        )
    with pytest.raises(ValidationError):
        InvoiceCorrectionRequest.model_validate(
            {
                "expected_version": 1,
                "grand_total": "1e20",
            }
        )


def test_invoice_approve_and_reject_request_validation() -> None:
    approve = InvoiceApproveRequest.model_validate({"expected_version": 2})
    assert approve.expected_version == 2

    with pytest.raises(ValidationError):
        InvoiceApproveRequest.model_validate({"expected_version": 1, "approved_by": "bad"})

    reject = InvoiceRejectRequest.model_validate(
        {"expected_version": 1, "reason": "  Duplicate vendor bill  "}
    )
    assert reject.reason == "Duplicate vendor bill"

    for bad_reason in ("", "   ", "ab", "x" * 1001):
        with pytest.raises(ValidationError):
            InvoiceRejectRequest.model_validate({"expected_version": 1, "reason": bad_reason})
