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
from app.grounding.matcher import ground_invoice_proposal
from app.preprocessing.schemas import (
    BoundingBox,
    PreprocessedDocument,
    PreprocessedPage,
    PreprocessedWord,
)

pytestmark = pytest.mark.unit


def _word(
    text: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    *,
    confidence: float | None = 0.92,
    page_index: int = 0,
) -> PreprocessedWord:
    return PreprocessedWord(
        text=text,
        bbox=BoundingBox(x0=x0, y0=y0, x1=x1, y1=y1),
        confidence=confidence,
        page_index=page_index,
    )


def _doc(pages: list[PreprocessedPage]) -> PreprocessedDocument:
    return PreprocessedDocument(
        document_id=uuid.uuid4(),
        mime_type="application/pdf",
        processing_path="ocr",
        page_count=len(pages),
        status="succeeded",
        pages=pages,
    )


def test_grounding_exact_normalized_unicode_and_multiline_matches() -> None:
    pages = [
        PreprocessedPage(
            page_index=0,
            width=1000.0,
            height=1400.0,
            processing_path="ocr",
            text="Synthetic\nSeller Pvt. Ltd. GSTIN 29ABCDE1234F1Z5",
            words=[
                _word("Ｓｙｎｔｈｅｔｉｃ", 0.10, 0.10, 0.25, 0.12, confidence=0.95),
                _word("Seller", 0.10, 0.13, 0.20, 0.15, confidence=0.88),
                _word("Pvt.", 0.21, 0.13, 0.28, 0.15, confidence=0.91),
                _word("Ltd.", 0.29, 0.13, 0.35, 0.15, confidence=0.93),
                _word("29ABCDE1234F1Z5", 0.10, 0.18, 0.35, 0.20, confidence=0.97),
                _word("INV-2026-001", 0.60, 0.18, 0.80, 0.20, confidence=0.96),
                _word("01/04/2026", 0.60, 0.22, 0.75, 0.24, confidence=0.90),
                _word("29-Karnataka", 0.60, 0.26, 0.78, 0.28, confidence=None),
            ],
        ),
        PreprocessedPage(
            page_index=1,
            width=1000.0,
            height=1400.0,
            processing_path="ocr",
            text="Cloud Accounting Suite 998314 ₹1,180.00 INR",
            words=[
                _word("Cloud", 0.10, 0.30, 0.18, 0.32, confidence=0.91),
                _word("Accounting", 0.19, 0.30, 0.32, 0.32, confidence=0.85),
                _word("Suite", 0.33, 0.30, 0.40, 0.32, confidence=0.89),
                _word("998314", 0.42, 0.30, 0.50, 0.32, confidence=0.94),
                _word("₹1,180.00", 0.70, 0.80, 0.85, 0.82, confidence=0.93),
                _word("INR", 0.86, 0.80, 0.92, 0.82, confidence=0.98),
            ],
        ),
    ]
    proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(
            supplier_name="Synthetic Seller Pvt. Ltd.",
            supplier_gstin="29ABCDE1234F1Z5",
            buyer_name=None,
            invoice_number="INV-2026-001",
            invoice_date=dt.date(2026, 4, 1),
            place_of_supply="29-Karnataka",
        ),
        line_items=[
            InvoiceLineItem(
                description="Cloud Accounting Suite",
                hsn_sac_code="998314",
                taxable_value=Decimal("1000.00"),
            )
        ],
        totals=InvoiceTotals(
            grand_total=Decimal("1180.00"),
            currency="INR",
        ),
    )

    result = ground_invoice_proposal(proposal, _doc(pages))
    by_path = {f.field_path: f for f in result.fields}

    # Unicode NFKC + multiline match preserves original proposed_value and min confidence.
    sup = by_path["header.supplier_name"]
    assert sup.status == "grounded"
    assert sup.proposed_value == "Synthetic Seller Pvt. Ltd."
    assert sup.match_method == "normalized"
    assert sup.page_index == 0
    assert len(sup.bboxes) == 4
    assert sup.ocr_confidence == 0.88

    # Exact identifier match.
    gstin = by_path["header.supplier_gstin"]
    assert gstin.status == "grounded"
    assert gstin.match_method == "exact"
    assert gstin.ocr_confidence == 0.97

    # Missing value stays missing.
    assert by_path["header.buyer_name"].status == "missing"
    assert by_path["header.buyer_name"].proposed_value is None

    # Date normalization (DD/MM/YYYY -> 2026-04-01).
    inv_date = by_path["header.invoice_date"]
    assert inv_date.status == "grounded"
    assert inv_date.proposed_value == "2026-04-01"
    assert inv_date.matched_text == "01/04/2026"
    assert inv_date.match_method == "normalized"

    # Page 0 None confidence preserved cleanly.
    pos = by_path["header.place_of_supply"]
    assert pos.status == "grounded"
    assert pos.ocr_confidence is None

    # Page 1 line item & normalized currency amount.
    desc = by_path["line_items[0].description"]
    assert desc.status == "grounded"
    assert desc.page_index == 1
    assert desc.ocr_confidence == 0.85

    assert by_path["line_items[0].hsn_sac_code"].status == "grounded"
    assert by_path["line_items[0].taxable_value"].status == "ungrounded"

    gt = by_path["totals.grand_total"]
    assert gt.status == "grounded"
    assert gt.matched_text == "₹1,180.00"
    assert gt.match_method == "normalized"
    assert gt.page_index == 1

    assert result.summary.total_fields == len(result.fields)
    assert result.summary.grounded_count >= 7


def test_grounding_never_equates_o_with_zero_or_i_with_one_or_fuzzy_matches_identifiers() -> None:
    pages = [
        PreprocessedPage(
            page_index=0,
            width=1000.0,
            height=1400.0,
            processing_path="ocr",
            text="29ABCDEI234F1ZS INV-2O26-OO1",
            words=[
                _word("29ABCDEI234F1ZS", 0.1, 0.1, 0.3, 0.12),
                _word("INV-2O26-OO1", 0.4, 0.1, 0.6, 0.12),
                _word("9983l4", 0.7, 0.1, 0.8, 0.12),
            ],
        )
    ]
    proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(
            supplier_gstin="29ABCDE1234F1Z5",
            invoice_number="INV-2026-001",
        ),
        line_items=[InvoiceLineItem(hsn_sac_code="998314")],
    )
    result = ground_invoice_proposal(proposal, _doc(pages))
    by_path = {f.field_path: f for f in result.fields}

    assert by_path["header.supplier_gstin"].status == "ungrounded"
    assert by_path["header.invoice_number"].status == "ungrounded"
    assert by_path["line_items[0].hsn_sac_code"].status == "ungrounded"


def test_grounding_marks_repeated_values_as_ambiguous_and_rejects_weak_fuzzy() -> None:
    pages = [
        PreprocessedPage(
            page_index=0,
            width=1000.0,
            height=1400.0,
            processing_path="ocr",
            text="18.00 18.00 Omega Logistics Ltd",
            words=[
                _word("18.00", 0.50, 0.30, 0.58, 0.32, confidence=0.95),
                _word("18.00", 0.50, 0.45, 0.58, 0.47, confidence=0.91),
                _word("Omega", 0.10, 0.10, 0.20, 0.12, confidence=0.90),
                _word("Logistics", 0.21, 0.10, 0.35, 0.12, confidence=0.90),
                _word("Ltd", 0.36, 0.10, 0.42, 0.12, confidence=0.90),
                _word("0.00", 0.70, 0.80, 0.78, 0.82, confidence=0.99),
            ],
        )
    ]
    proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(
            # Weak match vs Omega Logistics Ltd -> ungrounded.
            supplier_name="Alpha Consulting Corp",
        ),
        line_items=[
            InvoiceLineItem(
                tax_rate=Decimal("18.00"),  # appears twice -> ambiguous
            )
        ],
        totals=InvoiceTotals(
            round_off=Decimal("0.00"),  # zero is NOT missing -> grounded
            igst_total=None,  # None is missing
        ),
    )
    result = ground_invoice_proposal(proposal, _doc(pages))
    by_path = {f.field_path: f for f in result.fields}

    tax_rate = by_path["line_items[0].tax_rate"]
    assert tax_rate.status == "ambiguous"
    assert tax_rate.page_index is None
    assert tax_rate.bboxes == []
    assert len(tax_rate.candidates) == 2
    assert tax_rate.ambiguity_reason is not None

    assert by_path["header.supplier_name"].status == "ungrounded"
    assert by_path["totals.round_off"].status == "grounded"
    assert by_path["totals.round_off"].proposed_value == "0.00"
    assert by_path["totals.igst_total"].status == "missing"


def test_grounding_bounded_fuzzy_text_and_empty_ocr_words_never_fabricate_boxes() -> None:
    pages = [
        PreprocessedPage(
            page_index=0,
            width=1000.0,
            height=1400.0,
            processing_path="empty",
            # Text present, but words is empty -> must NOT fabricate boxes.
            text="Synthetic Seller Pvt Ltd",
            words=[],
        ),
        PreprocessedPage(
            page_index=1,
            width=1000.0,
            height=1400.0,
            processing_path="ocr",
            text="Cloud Accounting Subscripton",
            words=[
                _word("Cloud", 0.10, 0.20, 0.20, 0.22, confidence=0.84),
                _word("Accounting", 0.21, 0.20, 0.35, 0.22, confidence=0.81),
                _word("Subscripton", 0.36, 0.20, 0.52, 0.22, confidence=0.79),
            ],
        ),
    ]
    proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(supplier_name="Synthetic Seller Pvt Ltd"),
        line_items=[InvoiceLineItem(description="Cloud Accounting Subscription")],
    )
    result = ground_invoice_proposal(proposal, _doc(pages))
    by_path = {f.field_path: f for f in result.fields}

    # Empty words on page 0 -> ungrounded, no fabricated box.
    sup = by_path["header.supplier_name"]
    assert sup.status == "ungrounded"
    assert sup.bboxes == []
    assert sup.page_index is None

    # High-similarity (>= 0.88) typo -> bounded fuzzy match on page 1.
    desc = by_path["line_items[0].description"]
    assert desc.status == "grounded"
    assert desc.match_method == "fuzzy"
    assert desc.page_index == 1
    assert desc.ocr_confidence == 0.79
    assert len(desc.bboxes) == 3
