from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.confidence.schemas import (
    FieldConfidenceResult,
    FieldConfidenceSignal,
    InvoiceConfidenceSummary,
)
from app.extraction.schemas import ExtractedInvoiceProposal
from app.grounding.schemas import DocumentGroundingResultData, FieldGroundingResult
from app.validation.schemas import DocumentValidationResultData, ValidationFinding

_SCORE_QUANT = Decimal("0.0001")
_ZERO = Decimal("0.0000")
_ONE = Decimal("1.0000")

_BASE_SCORES: dict[tuple[str, str], Decimal] = {
    ("grounded", "exact"): Decimal("0.9500"),
    ("grounded", "normalized"): Decimal("0.9000"),
    ("grounded", "fuzzy"): Decimal("0.7500"),
    ("ambiguous", "exact"): Decimal("0.5500"),
    ("ambiguous", "normalized"): Decimal("0.5200"),
    ("ambiguous", "fuzzy"): Decimal("0.4500"),
    ("ungrounded", "none"): Decimal("0.2000"),
}

_OCR_HIGH_THRESHOLD = Decimal("0.9000")
_OCR_LOW_THRESHOLD = Decimal("0.7000")
_OCR_LOW_PENALTY_FACTOR = Decimal("0.5000")
_OCR_HIGH_BONUS = Decimal("0.0500")
_ERROR_PENALTY = Decimal("0.4000")
_WARNING_PENALTY = Decimal("0.1500")
_AGREEMENT_PENALTY_FACTOR = Decimal("0.2500")

_STATUS_PRIORITY: dict[str, int] = {"failed": 0, "passed": 1, "not_evaluated": 2}
_SEVERITY_PRIORITY: dict[str, int] = {"error": 0, "warning": 1, "info": 2}


def _deduplicate_findings(findings: list[ValidationFinding]) -> list[ValidationFinding]:
    """Deduplicate findings by (rule_code, field_path), keeping the strongest outcome."""
    best_by_key: dict[tuple[str, str], ValidationFinding] = {}
    for finding in findings:
        key = (finding.rule_code, finding.field_path)
        existing = best_by_key.get(key)
        if existing is None:
            best_by_key[key] = finding
            continue
        candidate_rank = (
            _STATUS_PRIORITY.get(finding.status, 99),
            _SEVERITY_PRIORITY.get(finding.severity, 99),
        )
        existing_rank = (
            _STATUS_PRIORITY.get(existing.status, 99),
            _SEVERITY_PRIORITY.get(existing.severity, 99),
        )
        if candidate_rank < existing_rank:
            best_by_key[key] = finding
    return [best_by_key[k] for k in sorted(best_by_key)]


def _q(val: Decimal) -> Decimal:
    return val.quantize(_SCORE_QUANT, rounding=ROUND_HALF_UP)


def _clamp_score(val: Decimal) -> Decimal:
    if val < _ZERO:
        return _ZERO
    if val > _ONE:
        return _ONE
    return _q(val)


def _extract_field_value_str(proposal: ExtractedInvoiceProposal, field_path: str) -> str | None:
    if field_path.startswith("header."):
        attr = field_path.split(".", 1)[1]
        val = getattr(proposal.header, attr, None)
    elif field_path.startswith("totals."):
        attr = field_path.split(".", 1)[1]
        val = getattr(proposal.totals, attr, None)
    elif field_path.startswith("line_items["):
        idx_part, attr = field_path.split("].", 1)
        idx = int(idx_part[len("line_items[") :])
        if idx >= len(proposal.line_items):
            return None
        val = getattr(proposal.line_items[idx], attr, None)
    else:
        return None

    if val is None:
        return None
    if isinstance(val, date):
        return val.isoformat()
    return str(val)


def _compute_attempt_agreement(
    field_path: str,
    attempt_proposals: list[ExtractedInvoiceProposal] | None,
) -> Decimal | None:
    if not attempt_proposals or len(attempt_proposals) < 2:
        return None
    values = [_extract_field_value_str(p, field_path) for p in attempt_proposals]
    counts: dict[str | None, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    max_count = max(counts.values())
    return _q(Decimal(max_count) / Decimal(len(values)))


def score_field(
    grounding_field: FieldGroundingResult,
    field_findings: list[ValidationFinding],
    *,
    attempt_proposals: list[ExtractedInvoiceProposal] | None = None,
) -> FieldConfidenceResult:
    """Compute a deterministic heuristic confidence score for a single field.

    Never uses LLM self-reported confidence and never fabricates missing OCR or
    multi-attempt agreement signals.
    """
    signals: list[FieldConfidenceSignal] = []

    if grounding_field.status == "missing":
        signals.append(
            FieldConfidenceSignal(
                signal_name="grounding_status",
                status="available",
                value="missing",
                impact=_ZERO,
                detail="Field value is missing in extracted proposal.",
            )
        )
        return FieldConfidenceResult(
            field_path=grounding_field.field_path,
            score=None,
            grounding_status="missing",
            match_method=grounding_field.match_method,
            ocr_confidence=None,
            validation_failed_errors=0,
            validation_failed_warnings=0,
            attempt_agreement=None,
            signals=signals,
            explanation="Field is missing; confidence score is unavailable.",
        )

    base = _BASE_SCORES.get(
        (grounding_field.status, grounding_field.match_method),
        Decimal("0.2000"),
    )
    signals.append(
        FieldConfidenceSignal(
            signal_name="grounding_status",
            status="available",
            value=f"{grounding_field.status}:{grounding_field.match_method}",
            impact=base,
            detail=(
                f"Base heuristic score from grounding={grounding_field.status}, "
                f"method={grounding_field.match_method}."
            ),
        )
    )
    running = base

    ocr_dec: Decimal | None = None
    if grounding_field.ocr_confidence is not None:
        ocr_dec = _q(Decimal(str(grounding_field.ocr_confidence)))
        ocr_impact = _ZERO
        if ocr_dec < _OCR_LOW_THRESHOLD:
            ocr_impact = -_q((_OCR_LOW_THRESHOLD - ocr_dec) * _OCR_LOW_PENALTY_FACTOR)
        elif (
            ocr_dec >= _OCR_HIGH_THRESHOLD
            and grounding_field.status == "grounded"
            and grounding_field.match_method == "exact"
        ):
            ocr_impact = _OCR_HIGH_BONUS
        running += ocr_impact
        signals.append(
            FieldConfidenceSignal(
                signal_name="ocr_confidence",
                status="available",
                value=str(ocr_dec),
                impact=ocr_impact,
                detail="OCR word confidence from matched source span.",
            )
        )
    else:
        signals.append(
            FieldConfidenceSignal(
                signal_name="ocr_confidence",
                status="unavailable",
                value=None,
                impact=_ZERO,
                detail="OCR word confidence is unavailable (e.g. text-layer or ungrounded).",
            )
        )

    deduped_findings = _deduplicate_findings(field_findings)
    err_count = sum(1 for f in deduped_findings if f.status == "failed" and f.severity == "error")
    warn_count = sum(
        1 for f in deduped_findings if f.status == "failed" and f.severity == "warning"
    )
    val_impact = _ZERO
    if err_count or warn_count:
        val_impact = -_q(
            (Decimal(err_count) * _ERROR_PENALTY) + (Decimal(warn_count) * _WARNING_PENALTY)
        )
        running += val_impact
        signals.append(
            FieldConfidenceSignal(
                signal_name="validation_findings",
                status="available",
                value=f"errors={err_count},warnings={warn_count}",
                impact=val_impact,
                detail="Penalty from deterministic validation failures on this field.",
            )
        )
    else:
        signals.append(
            FieldConfidenceSignal(
                signal_name="validation_findings",
                status="available",
                value="errors=0,warnings=0",
                impact=_ZERO,
                detail="No deterministic validation failures on this field.",
            )
        )

    agreement = _compute_attempt_agreement(grounding_field.field_path, attempt_proposals)
    if agreement is not None:
        agree_impact = -_q((_ONE - agreement) * _AGREEMENT_PENALTY_FACTOR)
        running += agree_impact
        signals.append(
            FieldConfidenceSignal(
                signal_name="attempt_agreement",
                status="available",
                value=str(agreement),
                impact=agree_impact,
                detail="Agreement across multiple extraction attempts.",
            )
        )
    else:
        signals.append(
            FieldConfidenceSignal(
                signal_name="attempt_agreement",
                status="unavailable",
                value=None,
                impact=_ZERO,
                detail="Single extraction attempt; multi-attempt agreement unavailable.",
            )
        )

    final_score = _clamp_score(running)
    explanation = (
        f"score={final_score} (grounding={grounding_field.status}/{grounding_field.match_method}, "
        f"ocr={ocr_dec if ocr_dec is not None else 'unavailable'}, "
        f"errors={err_count}, warnings={warn_count}, "
        f"agreement={agreement if agreement is not None else 'unavailable'})"
    )
    return FieldConfidenceResult(
        field_path=grounding_field.field_path,
        score=final_score,
        grounding_status=grounding_field.status,
        match_method=grounding_field.match_method,
        ocr_confidence=ocr_dec,
        validation_failed_errors=err_count,
        validation_failed_warnings=warn_count,
        attempt_agreement=agreement,
        signals=signals,
        explanation=explanation,
    )


def score_invoice_fields(
    grounding: DocumentGroundingResultData,
    validation: DocumentValidationResultData,
    *,
    required_field_paths: tuple[str, ...] = (
        "header.supplier_name",
        "header.invoice_number",
        "header.invoice_date",
        "totals.grand_total",
    ),
    attempt_proposals: list[ExtractedInvoiceProposal] | None = None,
) -> tuple[list[FieldConfidenceResult], InvoiceConfidenceSummary]:
    """Score all fields in grounding using deterministic signals."""
    findings_by_path: dict[str, list[ValidationFinding]] = {}
    for finding in validation.findings:
        findings_by_path.setdefault(finding.field_path, []).append(finding)

    field_scores = [
        score_field(
            g_field,
            findings_by_path.get(g_field.field_path, []),
            attempt_proposals=attempt_proposals,
        )
        for g_field in grounding.fields
    ]

    evaluated_scores = [f.score for f in field_scores if f.score is not None]
    missing_count = sum(1 for f in field_scores if f.score is None)
    mean_score = (
        _q(sum(evaluated_scores, Decimal("0")) / Decimal(len(evaluated_scores)))
        if evaluated_scores
        else None
    )
    min_score = min(evaluated_scores) if evaluated_scores else None

    score_map = {f.field_path: f.score for f in field_scores}
    req_scores = [score_map.get(p) for p in required_field_paths]
    required_min = (
        min(s for s in req_scores if s is not None)
        if req_scores and all(s is not None for s in req_scores)
        else None
    )

    summary = InvoiceConfidenceSummary(
        evaluated_field_count=len(evaluated_scores),
        missing_field_count=missing_count,
        mean_field_score=mean_score,
        min_field_score=min_score,
        required_min_score=required_min,
    )
    return field_scores, summary
