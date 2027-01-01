from __future__ import annotations

from decimal import Decimal

import pytest

from app.invoices.money import decimal_to_paise, initial_invoice_status_from_routing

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
