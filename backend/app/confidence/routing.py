from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.confidence.schemas import (
    DocumentConfidenceResultData,
    FieldConfidenceResult,
    InvoiceConfidenceSummary,
    RoutingDecision,
)
from app.confidence.scorer import score_invoice_fields
from app.extraction.schemas import ExtractedInvoiceProposal
from app.grounding.schemas import DocumentGroundingResultData
from app.validation.schemas import DocumentValidationResultData

DEFAULT_REQUIRED_FIELD_PATHS: tuple[str, ...] = (
    "header.supplier_name",
    "header.invoice_number",
    "header.invoice_date",
    "totals.grand_total",
)


@dataclass(frozen=True)
class RoutingPolicy:
    """Conservative invoice-level review routing thresholds.

    - ``min_required_field_score = 0.8500`` ensures required fields are backed by
      grounded exact/normalized OCR evidence without validation penalties.
    - ``min_overall_mean_score = 0.8000`` prevents invoices with widespread weak/fuzzy
      matches from qualifying for auto-approval eligibility.
    - ``high_risk_required_floor = 0.5000`` routes severely degraded required fields to
      ``incomplete_or_high_risk``.
    """

    min_required_field_score: Decimal = Decimal("0.8500")
    min_overall_mean_score: Decimal = Decimal("0.8000")
    high_risk_required_floor: Decimal = Decimal("0.5000")
    required_field_paths: tuple[str, ...] = DEFAULT_REQUIRED_FIELD_PATHS


def route_invoice(
    field_scores: list[FieldConfidenceResult],
    summary: InvoiceConfidenceSummary,
    grounding: DocumentGroundingResultData,
    validation: DocumentValidationResultData,
    *,
    policy: RoutingPolicy | None = None,
) -> RoutingDecision:
    """Apply conservative hard safety gates to determine invoice review routing."""
    active_policy = policy or RoutingPolicy()
    blocking_reasons: list[str] = []
    warning_reasons: list[str] = []
    high_risk = False

    # Gate 1: Validation must have evaluated checks and reported zero errors.
    if validation.summary.total_checks == 0 or validation.summary.passed_count == 0:
        high_risk = True
        blocking_reasons.append("Validation did not pass any checks.")

    if validation.summary.failed_error_count > 0:
        high_risk = True
        blocking_reasons.append(
            f"Validation reported {validation.summary.failed_error_count} error(s)."
        )

    # Gate 2: Required fields must be present, grounded (not missing/ungrounded/ambiguous),
    # and meet the required-field confidence threshold.
    grounding_map = {f.field_path: f for f in grounding.fields}
    score_map = {f.field_path: f for f in field_scores}

    for req_path in active_policy.required_field_paths:
        g_field = grounding_map.get(req_path)
        s_field = score_map.get(req_path)
        if g_field is None or g_field.status == "missing":
            high_risk = True
            blocking_reasons.append(f"Required field {req_path} is missing.")
            continue
        if g_field.status == "ungrounded":
            high_risk = True
            blocking_reasons.append(f"Required field {req_path} is ungrounded in OCR evidence.")
            continue
        if g_field.status == "ambiguous":
            blocking_reasons.append(f"Required field {req_path} has ambiguous OCR evidence.")
            continue
        if s_field is None or s_field.score is None:
            high_risk = True
            blocking_reasons.append(f"Required field {req_path} has unavailable confidence score.")
            continue
        if s_field.score < active_policy.high_risk_required_floor:
            high_risk = True
            blocking_reasons.append(
                f"Required field {req_path} score {s_field.score} is below high-risk floor "
                f"{active_policy.high_risk_required_floor}."
            )
        elif s_field.score < active_policy.min_required_field_score:
            blocking_reasons.append(
                f"Required field {req_path} score {s_field.score} is below threshold "
                f"{active_policy.min_required_field_score}."
            )

    # Gate 3: Non-required evaluated fields with ungrounded/ambiguous evidence require review.
    ungrounded_other = [
        f.field_path
        for f in grounding.fields
        if f.field_path not in active_policy.required_field_paths and f.status == "ungrounded"
    ]
    if ungrounded_other:
        blocking_reasons.append(f"{len(ungrounded_other)} field(s) have ungrounded OCR evidence.")

    ambiguous_other = [
        f.field_path
        for f in grounding.fields
        if f.field_path not in active_policy.required_field_paths and f.status == "ambiguous"
    ]
    if ambiguous_other:
        blocking_reasons.append(f"{len(ambiguous_other)} field(s) have ambiguous OCR evidence.")

    # Gate 4: Mean confidence floor.
    if summary.mean_field_score is None:
        high_risk = True
        blocking_reasons.append("No evaluated field confidence scores are available.")
    elif summary.mean_field_score < active_policy.min_overall_mean_score:
        blocking_reasons.append(
            f"Mean field score {summary.mean_field_score} is below threshold "
            f"{active_policy.min_overall_mean_score}."
        )

    # Gate 5: Validation warnings remain visible and prevent auto-approval eligibility.
    if validation.summary.failed_warning_count > 0:
        warning_reasons.append(
            f"Validation reported {validation.summary.failed_warning_count} warning(s)."
        )

    if high_risk:
        return RoutingDecision(
            outcome="incomplete_or_high_risk",
            auto_approval_eligible=False,
            approved=False,
            blocking_reasons=blocking_reasons,
            warning_reasons=warning_reasons,
            rationale="Invoice routed to incomplete_or_high_risk due to hard validation or "
            "required-evidence failures.",
        )

    if blocking_reasons or warning_reasons:
        return RoutingDecision(
            outcome="manual_review_required",
            auto_approval_eligible=False,
            approved=False,
            blocking_reasons=blocking_reasons,
            warning_reasons=warning_reasons,
            rationale="Invoice routed to manual_review_required due to warnings, ambiguity, "
            "or confidence thresholds.",
        )

    return RoutingDecision(
        outcome="auto_approval_eligible",
        auto_approval_eligible=True,
        approved=False,
        blocking_reasons=[],
        warning_reasons=[],
        rationale="All required fields are grounded and all deterministic validation checks "
        "passed above confidence thresholds (not yet approved).",
    )


def evaluate_confidence_and_routing(
    proposal: ExtractedInvoiceProposal,
    grounding: DocumentGroundingResultData,
    validation: DocumentValidationResultData,
    *,
    policy: RoutingPolicy | None = None,
    attempt_proposals: list[ExtractedInvoiceProposal] | None = None,
) -> DocumentConfidenceResultData:
    """Run deterministic field confidence scoring and invoice-level review routing."""
    active_policy = policy or RoutingPolicy()
    field_scores, summary = score_invoice_fields(
        grounding,
        validation,
        required_field_paths=active_policy.required_field_paths,
        attempt_proposals=attempt_proposals,
    )
    routing = route_invoice(
        field_scores,
        summary,
        grounding,
        validation,
        policy=active_policy,
    )
    return DocumentConfidenceResultData(
        document_id=validation.document_id,
        extraction_schema_version=proposal.schema_version,
        grounding_schema_version=grounding.schema_version,
        validation_schema_version=validation.schema_version,
        field_scores=field_scores,
        summary=summary,
        routing=routing,
    )
