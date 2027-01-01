from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

_ONE = Decimal("1")
_HUNDRED = Decimal("100")


def decimal_to_paise(amount: Decimal | None) -> int | None:
    """Convert a finite INR Decimal amount to integer paise using ROUND_HALF_UP.

    Preserves ``None`` so missing monetary fields are never coerced to zero.
    """
    if amount is None:
        return None
    if not amount.is_finite():
        raise ValueError("Monetary amount must be finite.")
    paise_dec = (amount * _HUNDRED).quantize(_ONE, rounding=ROUND_HALF_UP)
    return int(paise_dec)


def initial_invoice_status_from_routing(routing_outcome: str) -> str:
    """Map confidence routing outcome to initial canonical invoice status.

    Never returns ``approved``; ``auto_approval_eligible`` remains distinct from approval.
    """
    if routing_outcome == "auto_approval_eligible":
        return "auto_approval_eligible"
    if routing_outcome == "manual_review_required":
        return "needs_review"
    if routing_outcome == "incomplete_or_high_risk":
        return "high_risk_review"
    raise ValueError(f"Unsupported routing_outcome: {routing_outcome!r}")
