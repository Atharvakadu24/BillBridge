from __future__ import annotations

import copy
import datetime as dt
import uuid
from decimal import Decimal

import pytest

from app.confidence.routing import RoutingPolicy, evaluate_confidence_and_routing
from app.confidence.scorer import score_field
from app.extraction.schemas import (
    ExtractedInvoiceProposal,
    InvoiceHeader,
    InvoiceLineItem,
    InvoiceTotals,
)
from app.grounding.schemas import (
    DocumentGroundingResultData,
    FieldGroundingResult,
    GroundingCandidate,
    GroundingSummary,
)
from app.preprocessing.schemas import BoundingBox
from app.validation.engine import validate_invoice_proposal
from app.validation.gstin import compute_gstin_checksum

pytestmark = pytest.mark.unit


def _box() -> BoundingBox:
    return BoundingBox(x0=0.1, y0=0.1, x1=0.3, y1=0.12)


def _valid_proposal() -> ExtractedInvoiceProposal:
    gstin = f"29ABCDE1234F1Z{compute_gstin_checksum('29ABCDE1234F1Z')}"
    return ExtractedInvoiceProposal(
        header=InvoiceHeader(
            supplier_name="Synthetic Seller",
            supplier_gstin=gstin,
            invoice_number="INV-2026-001",
            invoice_date=dt.date(2026, 4, 1),
        ),
        line_items=[
            InvoiceLineItem(
                description="Cloud Accounting",
                quantity=Decimal("1"),
                rate=Decimal("1000.00"),
                taxable_value=Decimal("1000.00"),
                tax_rate=Decimal("18"),
                cgst_amount=Decimal("90.00"),
                sgst_amount=Decimal("90.00"),
            )
        ],
        totals=InvoiceTotals(
            taxable_total=Decimal("1000.00"),
            cgst_total=Decimal("90.00"),
            sgst_total=Decimal("90.00"),
            grand_total=Decimal("1180.00"),
            currency="INR",
        ),
    )


def _grounded_for(
    doc_id: uuid.UUID,
    overrides: dict[str, tuple[str, str, float | None]] | None = None,
) -> DocumentGroundingResultData:
    defaults: dict[str, tuple[str, str, float | None]] = {
        "header.supplier_name": ("grounded", "exact", 0.96),
        "header.supplier_gstin": ("grounded", "exact", 0.97),
        "header.invoice_number": ("grounded", "exact", 0.95),
        "header.invoice_date": ("grounded", "normalized", 0.94),
        "line_items[0].description": ("grounded", "exact", 0.93),
        "line_items[0].quantity": ("grounded", "exact", 0.95),
        "line_items[0].rate": ("grounded", "exact", 0.95),
        "line_items[0].taxable_value": ("grounded", "exact", 0.95),
        "line_items[0].tax_rate": ("grounded", "exact", 0.95),
        "line_items[0].cgst_amount": ("grounded", "exact", 0.95),
        "line_items[0].sgst_amount": ("grounded", "exact", 0.95),
        "totals.taxable_total": ("grounded", "exact", 0.96),
        "totals.cgst_total": ("grounded", "exact", 0.96),
        "totals.sgst_total": ("grounded", "exact", 0.96),
        "totals.grand_total": ("grounded", "exact", 0.98),
        "totals.currency": ("grounded", "exact", 0.99),
    }
    if overrides:
        defaults.update(overrides)

    fields: list[FieldGroundingResult] = []
    for path, (status, method, conf) in defaults.items():
        if status == "grounded":
            fields.append(
                FieldGroundingResult(
                    field_path=path,
                    proposed_value="val",
                    status="grounded",
                    matched_text="val",
                    page_index=0,
                    bboxes=[_box()],
                    ocr_confidence=conf,
                    match_method=method,  # type: ignore[arg-type]
                )
            )
        elif status == "ambiguous":
            cand = GroundingCandidate(
                matched_text="val",
                page_index=0,
                bboxes=[_box()],
                ocr_confidence=conf,
                match_method=method if method != "none" else "exact",  # type: ignore[arg-type]
                similarity=1.0,
            )
            fields.append(
                FieldGroundingResult(
                    field_path=path,
                    proposed_value="val",
                    status="ambiguous",
                    match_method=method,  # type: ignore[arg-type]
                    ambiguity_reason="Matched 2 spans.",
                    candidates=[cand, cand],
                )
            )
        else:
            fields.append(
                FieldGroundingResult(
                    field_path=path,
                    proposed_value=None if status == "missing" else "val",
                    status=status,  # type: ignore[arg-type]
                    match_method="none",
                )
            )

    return DocumentGroundingResultData(
        document_id=doc_id,
        extraction_schema_version="1.0",
        preprocessing_schema_version="1.0",
        fields=fields,
        summary=GroundingSummary(
            total_fields=len(fields),
            grounded_count=sum(1 for f in fields if f.status == "grounded"),
            ambiguous_count=sum(1 for f in fields if f.status == "ambiguous"),
            ungrounded_count=sum(1 for f in fields if f.status == "ungrounded"),
            missing_count=sum(1 for f in fields if f.status == "missing"),
        ),
    )


def test_field_scoring_signals_unavailable_and_penalties() -> None:
    exact_strong = score_field(
        FieldGroundingResult(
            field_path="header.invoice_number",
            proposed_value="INV-1",
            status="grounded",
            matched_text="INV-1",
            page_index=0,
            bboxes=[_box()],
            ocr_confidence=0.95,
            match_method="exact",
        ),
        [],
    )
    assert exact_strong.score == Decimal("1.0000")
    assert exact_strong.attempt_agreement is None
    assert any(
        s.signal_name == "attempt_agreement" and s.status == "unavailable"
        for s in exact_strong.signals
    )

    unavailable_ocr = score_field(
        FieldGroundingResult(
            field_path="header.invoice_number",
            proposed_value="INV-1",
            status="grounded",
            matched_text="INV-1",
            page_index=0,
            bboxes=[_box()],
            ocr_confidence=None,
            match_method="exact",
        ),
        [],
    )
    # Unavailable OCR confidence must NOT grant the high-OCR bonus.
    assert unavailable_ocr.score == Decimal("0.9500")
    assert any(
        s.signal_name == "ocr_confidence" and s.status == "unavailable"
        for s in unavailable_ocr.signals
    )

    fuzzy_low_ocr = score_field(
        FieldGroundingResult(
            field_path="header.supplier_name",
            proposed_value="Synthetic Seller",
            status="grounded",
            matched_text="Synthetc Seller",
            page_index=0,
            bboxes=[_box()],
            ocr_confidence=0.50,
            match_method="fuzzy",
        ),
        [],
    )
    assert fuzzy_low_ocr.score == Decimal("0.6500")

    missing = score_field(
        FieldGroundingResult(
            field_path="header.buyer_gstin",
            proposed_value=None,
            status="missing",
            match_method="none",
        ),
        [],
    )
    assert missing.score is None


def test_routing_auto_approval_eligible_and_no_mutation_or_actual_approval() -> None:
    doc_id = uuid.uuid4()
    proposal = _valid_proposal()
    grounding = _grounded_for(doc_id)
    validation = validate_invoice_proposal(proposal, grounding)

    snap_proposal = copy.deepcopy(proposal)
    snap_grounding = copy.deepcopy(grounding)
    snap_validation = copy.deepcopy(validation)

    first = evaluate_confidence_and_routing(proposal, grounding, validation)
    second = evaluate_confidence_and_routing(proposal, grounding, validation)

    assert first == second
    assert proposal == snap_proposal
    assert grounding == snap_grounding
    assert validation == snap_validation

    assert first.routing.outcome == "auto_approval_eligible"
    assert first.routing.auto_approval_eligible is True
    assert first.routing.approved is False
    assert first.routing.blocking_reasons == []
    assert first.routing.warning_reasons == []


def test_routing_hard_gates_block_auto_approval_on_validation_and_evidence_failures() -> None:
    doc_id = uuid.uuid4()

    # 1. Failed GSTIN checksum -> incomplete_or_high_risk even with high field scores.
    bad_gstin = _valid_proposal()
    assert bad_gstin.header.supplier_gstin is not None
    bad_gstin.header.supplier_gstin = bad_gstin.header.supplier_gstin[:-1] + (
        "A" if bad_gstin.header.supplier_gstin[-1] != "A" else "B"
    )
    g1 = _grounded_for(doc_id)
    v1 = validate_invoice_proposal(bad_gstin, g1)
    r1 = evaluate_confidence_and_routing(bad_gstin, g1, v1)
    assert r1.routing.outcome == "incomplete_or_high_risk"
    assert r1.routing.auto_approval_eligible is False
    assert r1.routing.approved is False

    # 2. Failed total reconciliation -> incomplete_or_high_risk.
    bad_total = _valid_proposal()
    bad_total.totals.grand_total = Decimal("9999.00")
    v2 = validate_invoice_proposal(bad_total, g1)
    r2 = evaluate_confidence_and_routing(bad_total, g1, v2)
    assert r2.routing.outcome == "incomplete_or_high_risk"
    assert r2.routing.auto_approval_eligible is False

    # 3. Missing required field -> incomplete_or_high_risk.
    missing_req = _valid_proposal()
    missing_req.header.invoice_number = None
    g3 = _grounded_for(doc_id, {"header.invoice_number": ("missing", "none", None)})
    v3 = validate_invoice_proposal(missing_req, g3)
    r3 = evaluate_confidence_and_routing(missing_req, g3, v3)
    assert r3.routing.outcome == "incomplete_or_high_risk"
    assert r3.routing.auto_approval_eligible is False

    # 4. Ungrounded required evidence -> incomplete_or_high_risk.
    p4 = _valid_proposal()
    g4 = _grounded_for(doc_id, {"totals.grand_total": ("ungrounded", "none", None)})
    v4 = validate_invoice_proposal(p4, g4)
    r4 = evaluate_confidence_and_routing(p4, g4, v4)
    assert r4.routing.outcome == "incomplete_or_high_risk"
    assert r4.routing.auto_approval_eligible is False

    # 5. Ambiguous required evidence -> manual_review_required.
    g5 = _grounded_for(doc_id, {"totals.grand_total": ("ambiguous", "exact", 0.95)})
    v5 = validate_invoice_proposal(p4, g5)
    r5 = evaluate_confidence_and_routing(p4, g5, v5)
    assert r5.routing.outcome == "manual_review_required"
    assert r5.routing.auto_approval_eligible is False

    # 6. Warning-only finding (missing line description) -> manual_review_required.
    warn_prop = _valid_proposal()
    warn_prop.line_items[0].description = None
    g6 = _grounded_for(doc_id, {"line_items[0].description": ("missing", "none", None)})
    v6 = validate_invoice_proposal(warn_prop, g6)
    assert v6.summary.overall_status == "valid_with_warnings"
    r6 = evaluate_confidence_and_routing(warn_prop, g6, v6)
    assert r6.routing.outcome == "manual_review_required"
    assert r6.routing.auto_approval_eligible is False
    assert r6.routing.warning_reasons

    # 7. High confidence floor override still blocked if a required field is ungrounded.
    permissive = RoutingPolicy(
        min_required_field_score=Decimal("0.1000"),
        min_overall_mean_score=Decimal("0.1000"),
        high_risk_required_floor=Decimal("0.1000"),
    )
    r7 = evaluate_confidence_and_routing(p4, g4, v4, policy=permissive)
    assert r7.routing.auto_approval_eligible is False

    # 8. Empty validation checks fail closed (never auto_approval_eligible).
    from app.validation.schemas import DocumentValidationResultData, ValidationSummary

    empty_val = DocumentValidationResultData(
        document_id=doc_id,
        extraction_schema_version="1.0",
        grounding_schema_version="1.0",
        findings=[],
        summary=ValidationSummary(
            total_checks=0,
            passed_count=0,
            failed_error_count=0,
            failed_warning_count=0,
            not_evaluated_count=0,
            overall_status="valid",
        ),
    )
    r8 = evaluate_confidence_and_routing(p4, g1, empty_val)
    assert r8.routing.outcome == "incomplete_or_high_risk"
    assert r8.routing.auto_approval_eligible is False


def test_confidence_deduplicates_findings_deterministically_without_mutation() -> None:
    from app.validation.schemas import (
        DocumentValidationResultData,
        ValidationFinding,
        ValidationSummary,
    )

    doc_id = uuid.uuid4()
    proposal = _valid_proposal()
    grounding = _grounded_for(doc_id)

    def _finding(
        rule_code: str,
        field_path: str,
        severity: str,
        status: str = "failed",
    ) -> ValidationFinding:
        return ValidationFinding(
            rule_code=rule_code,
            field_path=field_path,
            severity=severity,  # type: ignore[arg-type]
            status=status,  # type: ignore[arg-type]
            message=f"{rule_code} on {field_path}",
        )

    # 1. Duplicate identical findings apply penalty only once.
    dup_identical = [
        _finding("GSTIN_SUPPLIER_CHECKSUM", "header.supplier_gstin", "error"),
        _finding("GSTIN_SUPPLIER_CHECKSUM", "header.supplier_gstin", "error"),
        _finding("GSTIN_SUPPLIER_CHECKSUM", "header.supplier_gstin", "error"),
    ]
    g_gstin = FieldGroundingResult(
        field_path="header.supplier_gstin",
        proposed_value="29ABCDE1234F1Z5",
        status="grounded",
        matched_text="29ABCDE1234F1Z5",
        page_index=0,
        bboxes=[_box()],
        ocr_confidence=0.95,
        match_method="exact",
    )
    res_dup = score_field(g_gstin, dup_identical)
    assert res_dup.validation_failed_errors == 1
    assert res_dup.score == Decimal("0.6000")  # 1.0000 - 0.4000 once

    # 2. Same rule and field with different severities preserves strongest penalty (error > warning)
    #    and is identical in forward or reversed order.
    mixed_sev = [
        _finding("GSTIN_SUPPLIER_CHECKSUM", "header.supplier_gstin", "warning"),
        _finding("GSTIN_SUPPLIER_CHECKSUM", "header.supplier_gstin", "error"),
        _finding("GSTIN_SUPPLIER_CHECKSUM", "header.supplier_gstin", "info"),
    ]
    res_fwd = score_field(g_gstin, mixed_sev)
    res_rev = score_field(g_gstin, list(reversed(mixed_sev)))
    assert res_fwd == res_rev
    assert res_fwd.validation_failed_errors == 1
    assert res_fwd.validation_failed_warnings == 0
    assert res_fwd.score == Decimal("0.6000")

    # 3. Distinct rule codes on the same field both apply.
    distinct_rules = [
        _finding("GSTIN_SUPPLIER_FORMAT", "header.supplier_gstin", "warning"),
        _finding("GSTIN_SUPPLIER_CHECKSUM", "header.supplier_gstin", "error"),
    ]
    res_distinct = score_field(g_gstin, distinct_rules)
    assert res_distinct.validation_failed_errors == 1
    assert res_distinct.validation_failed_warnings == 1
    assert res_distinct.score == Decimal("0.4500")  # 1.0000 - 0.4000 - 0.1500

    # 4. Same rule code on different fields applies independently; original findings stay intact.
    same_rule_diff_fields = [
        _finding("REQ_FIELD", "header.supplier_name", "warning"),
        _finding("REQ_FIELD", "header.invoice_number", "warning"),
        _finding("REQ_FIELD", "header.invoice_number", "warning"),  # duplicate on invoice_number
    ]
    val_doc = DocumentValidationResultData(
        document_id=doc_id,
        extraction_schema_version="1.0",
        grounding_schema_version="1.0",
        findings=same_rule_diff_fields,
        summary=ValidationSummary(
            total_checks=3,
            passed_count=1,
            failed_error_count=0,
            failed_warning_count=3,
            not_evaluated_count=0,
            overall_status="valid_with_warnings",
        ),
    )
    snap_val = copy.deepcopy(val_doc)
    out_fwd = evaluate_confidence_and_routing(proposal, grounding, val_doc)
    val_rev = val_doc.model_copy(update={"findings": list(reversed(same_rule_diff_fields))})
    out_rev = evaluate_confidence_and_routing(proposal, grounding, val_rev)

    assert out_fwd == out_rev
    assert val_doc == snap_val
    by_path = {f.field_path: f for f in out_fwd.field_scores}
    assert by_path["header.supplier_name"].validation_failed_warnings == 1
    assert by_path["header.invoice_number"].validation_failed_warnings == 1
