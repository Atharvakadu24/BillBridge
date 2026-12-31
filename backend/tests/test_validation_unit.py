from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

import pytest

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
from app.preprocessing.schemas import BoundingBox
from app.validation.engine import validate_invoice_proposal
from app.validation.gstin import compute_gstin_checksum, validate_gstin

pytestmark = pytest.mark.unit


def _valid_gstin(prefix14: str = "29ABCDE1234F1Z") -> str:
    return f"{prefix14}{compute_gstin_checksum(prefix14)}"


def _grounding_for(
    doc_id: uuid.UUID,
    statuses: dict[str, str] | None = None,
) -> DocumentGroundingResultData:
    fields: list[FieldGroundingResult] = []
    for path, status in (statuses or {}).items():
        if status == "grounded":
            fields.append(
                FieldGroundingResult(
                    field_path=path,
                    proposed_value="val",
                    status="grounded",
                    matched_text="val",
                    page_index=0,
                    bboxes=[BoundingBox(x0=0.1, y0=0.1, x1=0.2, y1=0.12)],
                    ocr_confidence=0.95,
                    match_method="exact",
                )
            )
        else:
            fields.append(
                FieldGroundingResult(
                    field_path=path,
                    proposed_value="val",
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


def test_gstin_validation_format_and_checksum() -> None:
    valid = _valid_gstin("29ABCDE1234F1Z")
    res = validate_gstin(valid)
    assert res.format_valid is True
    assert res.checksum_valid is True

    # Wrong checksum (change last character)
    wrong_check = valid[:-1] + ("A" if valid[-1] != "A" else "B")
    bad_cs = validate_gstin(wrong_check)
    assert bad_cs.format_valid is True
    assert bad_cs.checksum_valid is False
    assert bad_cs.expected_checksum == valid[-1]

    # Invalid length
    assert validate_gstin("29ABCDE1234F1Z").format_valid is False
    # Invalid non-alphanumeric
    assert validate_gstin("29ABCDE1234F1Z!").format_valid is False
    # Invalid state code 00 or 55
    assert validate_gstin("00ABCDE1234F1Z5").format_valid is False
    assert validate_gstin("55ABCDE1234F1Z5").format_valid is False
    # Invalid PAN structure
    assert validate_gstin("2912345ABCDE1Z5").format_valid is False
    # Invalid entity '0' or position 14 != 'Z'
    assert validate_gstin("29ABCDE1234F0Z5").format_valid is False
    assert validate_gstin("29ABCDE1234F1X5").format_valid is False


def test_valid_invoice_reconciles_and_preserves_evidence_and_determinism() -> None:
    doc_id = uuid.uuid4()
    sup_gstin = _valid_gstin("29ABCDE1234F1Z")
    buy_gstin = _valid_gstin("27AAACB1234F1Z")
    proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(
            supplier_name="Synthetic Seller Pvt Ltd",
            supplier_gstin=sup_gstin,
            buyer_name="Synthetic Buyer LLP",
            buyer_gstin=buy_gstin,
            invoice_number="INV-2026-001",
            invoice_date=dt.date(2026, 4, 1),
        ),
        line_items=[
            InvoiceLineItem(
                description="Cloud Subscription",
                quantity=Decimal("3"),
                rate=Decimal("333.33"),
                taxable_value=Decimal("999.99"),
                tax_rate=Decimal("18"),
                cgst_amount=Decimal("90.00"),
                sgst_amount=Decimal("90.00"),
            )
        ],
        totals=InvoiceTotals(
            taxable_total=Decimal("999.99"),
            cgst_total=Decimal("90.00"),
            sgst_total=Decimal("90.00"),
            round_off=Decimal("0.01"),
            grand_total=Decimal("1180.00"),
            currency="INR",
        ),
    )
    grounding = _grounding_for(
        doc_id,
        {
            "header.supplier_gstin": "grounded",
            "totals.grand_total": "ambiguous",
            "header.invoice_number": "ungrounded",
        },
    )

    first = validate_invoice_proposal(proposal, grounding)
    second = validate_invoice_proposal(proposal, grounding)
    assert first == second
    assert first.summary.overall_status == "valid"
    assert first.summary.failed_error_count == 0
    assert first.summary.failed_warning_count == 0

    by_rule = {(f.rule_code, f.field_path): f for f in first.findings}
    assert by_rule[("GSTIN_SUPPLIER_CHECKSUM", "header.supplier_gstin")].status == "passed"
    assert (
        by_rule[("GSTIN_SUPPLIER_CHECKSUM", "header.supplier_gstin")]
        .evidence_refs[0]
        .grounding_status
        == "grounded"
    )
    assert (
        by_rule[("REQ_INVOICE_NUMBER", "header.invoice_number")].evidence_refs[0].grounding_status
        == "ungrounded"
    )
    assert by_rule[("LINE_QTY_RATE_TAXABLE", "line_items[0].taxable_value")].status == "passed"
    assert by_rule[("LINE_TAX_RATE_CONSISTENCY", "line_items[0].tax_rate")].status == "passed"
    assert by_rule[("INV_GRAND_TOTAL_RECONCILE", "totals.grand_total")].status == "passed"


def test_validation_detects_arithmetic_tax_component_and_date_failures() -> None:
    doc_id = uuid.uuid4()
    sup_gstin = _valid_gstin("29ABCDE1234F1Z")
    bad_checksum_gstin = sup_gstin[:-1] + ("A" if sup_gstin[-1] != "A" else "B")
    proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(
            supplier_name="Synthetic Seller",
            supplier_gstin=bad_checksum_gstin,
            invoice_number="INV-99",
            invoice_date=dt.date(1850, 1, 1),  # impossible pre-1900 invoice date
        ),
        line_items=[
            InvoiceLineItem(
                description=None,  # warning
                quantity=Decimal("2"),
                rate=Decimal("100.00"),
                taxable_value=Decimal("250.00"),  # != 200.00
                tax_rate=Decimal("18"),
                cgst_amount=Decimal("20.00"),
                sgst_amount=Decimal("20.00"),
                igst_amount=Decimal("10.00"),  # contradictory positive IGST + CGST/SGST
            )
        ],
        totals=InvoiceTotals(
            taxable_total=Decimal("300.00"),  # != 250.00
            cgst_total=Decimal("20.00"),
            sgst_total=Decimal("20.00"),
            igst_total=Decimal("10.00"),  # contradictory
            grand_total=Decimal("400.00"),  # != 350.00
        ),
    )
    grounding = _grounding_for(doc_id, {"header.supplier_gstin": "grounded"})
    result = validate_invoice_proposal(proposal, grounding)

    assert result.summary.overall_status == "invalid"
    assert result.summary.failed_warning_count == 1

    by_rule = {(f.rule_code, f.field_path): f for f in result.findings}
    assert by_rule[("GSTIN_SUPPLIER_FORMAT", "header.supplier_gstin")].status == "passed"
    assert by_rule[("GSTIN_SUPPLIER_CHECKSUM", "header.supplier_gstin")].status == "failed"
    assert by_rule[("DATE_INVOICE_RANGE", "header.invoice_date")].status == "failed"
    assert by_rule[("REQ_LINE_DESCRIPTION", "line_items[0].description")].status == "failed"
    assert by_rule[("LINE_QTY_RATE_TAXABLE", "line_items[0].taxable_value")].status == "failed"
    assert by_rule[("LINE_TAX_RATE_CONSISTENCY", "line_items[0].tax_rate")].status == "failed"
    assert by_rule[("LINE_TAX_COMPONENT_CONSISTENCY", "line_items[0]")].status == "failed"
    assert by_rule[("INV_TAXABLE_TOTAL_RECONCILE", "totals.taxable_total")].status == "failed"
    assert by_rule[("INV_TAX_COMPONENT_CONSISTENCY", "totals")].status == "failed"
    assert by_rule[("INV_GRAND_TOTAL_RECONCILE", "totals.grand_total")].status == "failed"


def test_validation_marks_missing_inputs_as_not_evaluated_without_false_errors() -> None:
    doc_id = uuid.uuid4()
    proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(
            supplier_name="Minimal Seller",
            supplier_gstin=None,
            invoice_number="INV-1",
            invoice_date=dt.date(2026, 4, 1),
        ),
        line_items=[
            InvoiceLineItem(
                description="Consulting Service",
                taxable_value=Decimal("1000.00"),
                # quantity, rate, tax_rate, gst amounts all None
            )
        ],
        totals=InvoiceTotals(grand_total=Decimal("1000.00")),
    )
    result = validate_invoice_proposal(proposal, _grounding_for(doc_id))
    assert result.summary.overall_status == "valid"
    assert result.summary.not_evaluated_count > 0

    by_rule = {(f.rule_code, f.field_path): f for f in result.findings}
    assert by_rule[("GSTIN_SUPPLIER_FORMAT", "header.supplier_gstin")].status == "not_evaluated"
    assert by_rule[("LINE_QTY_RATE_TAXABLE", "line_items[0].taxable_value")].status == (
        "not_evaluated"
    )
    assert by_rule[("INV_GRAND_TOTAL_RECONCILE", "totals.grand_total")].status == "not_evaluated"
