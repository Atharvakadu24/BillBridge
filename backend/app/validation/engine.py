from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.extraction.schemas import ExtractedInvoiceProposal
from app.grounding.schemas import DocumentGroundingResultData, FieldGroundingResult
from app.validation.gstin import validate_gstin
from app.validation.schemas import (
    ARITHMETIC_TOLERANCE,
    DocumentValidationResultData,
    EvidenceReference,
    OverallValidationStatus,
    ValidationFinding,
    ValidationSeverity,
    ValidationStatus,
    ValidationSummary,
)

_PAISE_QUANT = Decimal("0.01")
_MIN_REASONABLE_DATE = date(1900, 1, 1)
_MAX_REASONABLE_DATE = date(2100, 12, 31)


def _quantize_money(value: Decimal) -> Decimal:
    return value.quantize(_PAISE_QUANT, rounding=ROUND_HALF_UP)


def _evidence_for(
    grounding_map: dict[str, FieldGroundingResult],
    *field_paths: str,
) -> list[EvidenceReference]:
    refs: list[EvidenceReference] = []
    for path in field_paths:
        item = grounding_map.get(path)
        if item is None:
            continue
        refs.append(
            EvidenceReference(
                field_path=item.field_path,
                grounding_status=item.status,
                page_index=item.page_index,
                bboxes=item.bboxes,
                ocr_confidence=item.ocr_confidence,
            )
        )
    return refs


def _make_finding(
    *,
    rule_code: str,
    field_path: str,
    severity: ValidationSeverity,
    status: ValidationStatus,
    message: str,
    grounding_map: dict[str, FieldGroundingResult],
    evidence_paths: tuple[str, ...] | None = None,
    actual_value: str | None = None,
    expected_value: str | None = None,
) -> ValidationFinding:
    paths = evidence_paths if evidence_paths is not None else (field_path,)
    return ValidationFinding(
        rule_code=rule_code,
        field_path=field_path,
        severity=severity,
        status=status,
        message=message,
        actual_value=actual_value,
        expected_value=expected_value,
        evidence_refs=_evidence_for(grounding_map, *paths),
    )


def _validate_gstin_field(
    *,
    prefix: str,
    field_path: str,
    value: str | None,
    grounding_map: dict[str, FieldGroundingResult],
) -> list[ValidationFinding]:
    if value is None or not value.strip():
        return [
            _make_finding(
                rule_code=f"{prefix}_FORMAT",
                field_path=field_path,
                severity="error",
                status="not_evaluated",
                message="GSTIN not provided; structural validation skipped.",
                grounding_map=grounding_map,
            ),
            _make_finding(
                rule_code=f"{prefix}_CHECKSUM",
                field_path=field_path,
                severity="error",
                status="not_evaluated",
                message="GSTIN not provided; checksum validation skipped.",
                grounding_map=grounding_map,
            ),
        ]

    res = validate_gstin(value)
    if not res.format_valid:
        return [
            _make_finding(
                rule_code=f"{prefix}_FORMAT",
                field_path=field_path,
                severity="error",
                status="failed",
                message=res.format_error or "Invalid GSTIN format.",
                actual_value=res.normalized,
                grounding_map=grounding_map,
            ),
            _make_finding(
                rule_code=f"{prefix}_CHECKSUM",
                field_path=field_path,
                severity="error",
                status="not_evaluated",
                message="GSTIN checksum skipped because format is invalid.",
                actual_value=res.normalized,
                grounding_map=grounding_map,
            ),
        ]

    findings = [
        _make_finding(
            rule_code=f"{prefix}_FORMAT",
            field_path=field_path,
            severity="error",
            status="passed",
            message="GSTIN structure is valid (registration status not externally verified).",
            actual_value=res.normalized,
            grounding_map=grounding_map,
        )
    ]
    if res.checksum_valid:
        findings.append(
            _make_finding(
                rule_code=f"{prefix}_CHECKSUM",
                field_path=field_path,
                severity="error",
                status="passed",
                message="GSTIN Mod-36 checksum is valid.",
                actual_value=res.normalized,
                grounding_map=grounding_map,
            )
        )
    else:
        findings.append(
            _make_finding(
                rule_code=f"{prefix}_CHECKSUM",
                field_path=field_path,
                severity="error",
                status="failed",
                message="GSTIN Mod-36 checksum mismatch.",
                actual_value=res.normalized,
                expected_value=(
                    f"{res.normalized[:14]}{res.expected_checksum}"
                    if res.expected_checksum
                    else None
                ),
                grounding_map=grounding_map,
            )
        )
    return findings


def validate_invoice_proposal(
    proposal: ExtractedInvoiceProposal,
    grounding: DocumentGroundingResultData,
) -> DocumentValidationResultData:
    """Deterministically validate an ExtractedInvoiceProposal with grounding evidence."""
    grounding_map = {f.field_path: f for f in grounding.fields}
    findings: list[ValidationFinding] = []

    # --- A. Required header & structural fields ---
    header = proposal.header
    if header.supplier_name and header.supplier_name.strip():
        findings.append(
            _make_finding(
                rule_code="REQ_SUPPLIER_NAME",
                field_path="header.supplier_name",
                severity="error",
                status="passed",
                message="Supplier name is present.",
                grounding_map=grounding_map,
            )
        )
    else:
        findings.append(
            _make_finding(
                rule_code="REQ_SUPPLIER_NAME",
                field_path="header.supplier_name",
                severity="error",
                status="failed",
                message="Supplier name is missing.",
                grounding_map=grounding_map,
            )
        )

    if header.buyer_name and header.buyer_name.strip():
        findings.append(
            _make_finding(
                rule_code="INFO_BUYER_NAME",
                field_path="header.buyer_name",
                severity="info",
                status="passed",
                message="Buyer name is present.",
                grounding_map=grounding_map,
            )
        )
    else:
        findings.append(
            _make_finding(
                rule_code="INFO_BUYER_NAME",
                field_path="header.buyer_name",
                severity="info",
                status="not_evaluated",
                message="Buyer name is not provided.",
                grounding_map=grounding_map,
            )
        )

    if header.invoice_number and header.invoice_number.strip():
        findings.append(
            _make_finding(
                rule_code="REQ_INVOICE_NUMBER",
                field_path="header.invoice_number",
                severity="error",
                status="passed",
                message="Invoice number is present.",
                grounding_map=grounding_map,
            )
        )
    else:
        findings.append(
            _make_finding(
                rule_code="REQ_INVOICE_NUMBER",
                field_path="header.invoice_number",
                severity="error",
                status="failed",
                message="Invoice number is missing.",
                grounding_map=grounding_map,
            )
        )

    if header.invoice_date is not None:
        findings.append(
            _make_finding(
                rule_code="REQ_INVOICE_DATE",
                field_path="header.invoice_date",
                severity="error",
                status="passed",
                message="Invoice date is present.",
                actual_value=header.invoice_date.isoformat(),
                grounding_map=grounding_map,
            )
        )
    else:
        findings.append(
            _make_finding(
                rule_code="REQ_INVOICE_DATE",
                field_path="header.invoice_date",
                severity="error",
                status="failed",
                message="Invoice date is missing.",
                grounding_map=grounding_map,
            )
        )

    # --- B. GSTIN structural & checksum validation ---
    findings.extend(
        _validate_gstin_field(
            prefix="GSTIN_SUPPLIER",
            field_path="header.supplier_gstin",
            value=header.supplier_gstin,
            grounding_map=grounding_map,
        )
    )
    findings.extend(
        _validate_gstin_field(
            prefix="GSTIN_BUYER",
            field_path="header.buyer_gstin",
            value=header.buyer_gstin,
            grounding_map=grounding_map,
        )
    )

    # --- C. Invoice date consistency ---
    if header.invoice_date is None:
        findings.append(
            _make_finding(
                rule_code="DATE_INVOICE_RANGE",
                field_path="header.invoice_date",
                severity="error",
                status="not_evaluated",
                message="Invoice date missing; range check skipped.",
                grounding_map=grounding_map,
            )
        )
    elif _MIN_REASONABLE_DATE <= header.invoice_date <= _MAX_REASONABLE_DATE:
        findings.append(
            _make_finding(
                rule_code="DATE_INVOICE_RANGE",
                field_path="header.invoice_date",
                severity="error",
                status="passed",
                message="Invoice date is within reasonable calendar bounds.",
                actual_value=header.invoice_date.isoformat(),
                grounding_map=grounding_map,
            )
        )
    else:
        findings.append(
            _make_finding(
                rule_code="DATE_INVOICE_RANGE",
                field_path="header.invoice_date",
                severity="error",
                status="failed",
                message="Invoice date is outside reasonable calendar bounds (1900-2100).",
                actual_value=header.invoice_date.isoformat(),
                grounding_map=grounding_map,
            )
        )

    # --- D. Line-item presence and arithmetic ---
    if proposal.line_items:
        findings.append(
            _make_finding(
                rule_code="REQ_LINE_ITEMS_PRESENT",
                field_path="line_items",
                severity="error",
                status="passed",
                message=f"Invoice contains {len(proposal.line_items)} line item(s).",
                actual_value=str(len(proposal.line_items)),
                grounding_map=grounding_map,
                evidence_paths=(),
            )
        )
    else:
        findings.append(
            _make_finding(
                rule_code="REQ_LINE_ITEMS_PRESENT",
                field_path="line_items",
                severity="error",
                status="failed",
                message="Invoice must contain at least one line item.",
                actual_value="0",
                grounding_map=grounding_map,
                evidence_paths=(),
            )
        )

    for idx, item in enumerate(proposal.line_items):
        prefix = f"line_items[{idx}]"
        if item.description and item.description.strip():
            findings.append(
                _make_finding(
                    rule_code="REQ_LINE_DESCRIPTION",
                    field_path=f"{prefix}.description",
                    severity="warning",
                    status="passed",
                    message="Line item description is present.",
                    grounding_map=grounding_map,
                )
            )
        else:
            findings.append(
                _make_finding(
                    rule_code="REQ_LINE_DESCRIPTION",
                    field_path=f"{prefix}.description",
                    severity="warning",
                    status="failed",
                    message="Line item description is missing.",
                    grounding_map=grounding_map,
                )
            )

        if item.taxable_value is not None:
            findings.append(
                _make_finding(
                    rule_code="REQ_LINE_TAXABLE_VALUE",
                    field_path=f"{prefix}.taxable_value",
                    severity="error",
                    status="passed",
                    message="Line item taxable value is present.",
                    actual_value=str(item.taxable_value),
                    grounding_map=grounding_map,
                )
            )
        else:
            findings.append(
                _make_finding(
                    rule_code="REQ_LINE_TAXABLE_VALUE",
                    field_path=f"{prefix}.taxable_value",
                    severity="error",
                    status="failed",
                    message="Line item taxable value is missing.",
                    grounding_map=grounding_map,
                )
            )

        # Quantity * rate vs taxable_value
        if item.quantity is not None and item.rate is not None and item.taxable_value is not None:
            expected_taxable = _quantize_money(item.quantity * item.rate)
            actual_taxable = _quantize_money(item.taxable_value)
            diff = abs(expected_taxable - actual_taxable)
            if diff <= ARITHMETIC_TOLERANCE:
                findings.append(
                    _make_finding(
                        rule_code="LINE_QTY_RATE_TAXABLE",
                        field_path=f"{prefix}.taxable_value",
                        severity="error",
                        status="passed",
                        message="Line item quantity * rate reconciles with taxable value.",
                        actual_value=str(actual_taxable),
                        expected_value=str(expected_taxable),
                        grounding_map=grounding_map,
                        evidence_paths=(
                            f"{prefix}.quantity",
                            f"{prefix}.rate",
                            f"{prefix}.taxable_value",
                        ),
                    )
                )
            else:
                findings.append(
                    _make_finding(
                        rule_code="LINE_QTY_RATE_TAXABLE",
                        field_path=f"{prefix}.taxable_value",
                        severity="error",
                        status="failed",
                        message=(
                            "Line item quantity * rate does not reconcile with taxable value."
                        ),
                        actual_value=str(actual_taxable),
                        expected_value=str(expected_taxable),
                        grounding_map=grounding_map,
                        evidence_paths=(
                            f"{prefix}.quantity",
                            f"{prefix}.rate",
                            f"{prefix}.taxable_value",
                        ),
                    )
                )
        else:
            findings.append(
                _make_finding(
                    rule_code="LINE_QTY_RATE_TAXABLE",
                    field_path=f"{prefix}.taxable_value",
                    severity="error",
                    status="not_evaluated",
                    message=(
                        "Quantity, rate, or taxable value missing; line arithmetic not evaluated."
                    ),
                    grounding_map=grounding_map,
                    evidence_paths=(
                        f"{prefix}.quantity",
                        f"{prefix}.rate",
                        f"{prefix}.taxable_value",
                    ),
                )
            )

        # Taxable value * tax_rate / 100 vs reported GST amounts
        has_gst_amount = any(
            amt is not None for amt in (item.cgst_amount, item.sgst_amount, item.igst_amount)
        )
        if item.taxable_value is not None and item.tax_rate is not None and has_gst_amount:
            expected_tax = _quantize_money(item.taxable_value * item.tax_rate / Decimal("100"))
            actual_tax = _quantize_money(
                (item.cgst_amount or Decimal("0"))
                + (item.sgst_amount or Decimal("0"))
                + (item.igst_amount or Decimal("0"))
            )
            if abs(expected_tax - actual_tax) <= ARITHMETIC_TOLERANCE:
                findings.append(
                    _make_finding(
                        rule_code="LINE_TAX_RATE_CONSISTENCY",
                        field_path=f"{prefix}.tax_rate",
                        severity="error",
                        status="passed",
                        message="Line item tax rate reconciles with reported GST amounts.",
                        actual_value=str(actual_tax),
                        expected_value=str(expected_tax),
                        grounding_map=grounding_map,
                        evidence_paths=(
                            f"{prefix}.taxable_value",
                            f"{prefix}.tax_rate",
                            f"{prefix}.cgst_amount",
                            f"{prefix}.sgst_amount",
                            f"{prefix}.igst_amount",
                        ),
                    )
                )
            else:
                findings.append(
                    _make_finding(
                        rule_code="LINE_TAX_RATE_CONSISTENCY",
                        field_path=f"{prefix}.tax_rate",
                        severity="error",
                        status="failed",
                        message=(
                            "Line item tax rate does not reconcile with reported GST amounts."
                        ),
                        actual_value=str(actual_tax),
                        expected_value=str(expected_tax),
                        grounding_map=grounding_map,
                        evidence_paths=(
                            f"{prefix}.taxable_value",
                            f"{prefix}.tax_rate",
                            f"{prefix}.cgst_amount",
                            f"{prefix}.sgst_amount",
                            f"{prefix}.igst_amount",
                        ),
                    )
                )
        else:
            findings.append(
                _make_finding(
                    rule_code="LINE_TAX_RATE_CONSISTENCY",
                    field_path=f"{prefix}.tax_rate",
                    severity="error",
                    status="not_evaluated",
                    message="Insufficient tax inputs; line tax-rate consistency not evaluated.",
                    grounding_map=grounding_map,
                    evidence_paths=(
                        f"{prefix}.taxable_value",
                        f"{prefix}.tax_rate",
                    ),
                )
            )

        # Line tax-component consistency (IGST vs CGST/SGST)
        pos_igst = item.igst_amount is not None and item.igst_amount > Decimal("0")
        pos_cgst = item.cgst_amount is not None and item.cgst_amount > Decimal("0")
        pos_sgst = item.sgst_amount is not None and item.sgst_amount > Decimal("0")
        if pos_igst and (pos_cgst or pos_sgst):
            findings.append(
                _make_finding(
                    rule_code="LINE_TAX_COMPONENT_CONSISTENCY",
                    field_path=prefix,
                    severity="error",
                    status="failed",
                    message="Line item has contradictory positive IGST and CGST/SGST amounts.",
                    grounding_map=grounding_map,
                    evidence_paths=(
                        f"{prefix}.cgst_amount",
                        f"{prefix}.sgst_amount",
                        f"{prefix}.igst_amount",
                    ),
                )
            )
        elif has_gst_amount:
            findings.append(
                _make_finding(
                    rule_code="LINE_TAX_COMPONENT_CONSISTENCY",
                    field_path=prefix,
                    severity="error",
                    status="passed",
                    message="Line item tax components do not mix positive IGST with CGST/SGST.",
                    grounding_map=grounding_map,
                    evidence_paths=(
                        f"{prefix}.cgst_amount",
                        f"{prefix}.sgst_amount",
                        f"{prefix}.igst_amount",
                    ),
                )
            )
        else:
            findings.append(
                _make_finding(
                    rule_code="LINE_TAX_COMPONENT_CONSISTENCY",
                    field_path=prefix,
                    severity="error",
                    status="not_evaluated",
                    message="No GST component amounts present on line item.",
                    grounding_map=grounding_map,
                    evidence_paths=(),
                )
            )

    # --- E & F. Invoice-level totals & tax-component consistency ---
    totals = proposal.totals
    if totals.grand_total is not None:
        findings.append(
            _make_finding(
                rule_code="REQ_GRAND_TOTAL",
                field_path="totals.grand_total",
                severity="error",
                status="passed",
                message="Grand total is present.",
                actual_value=str(totals.grand_total),
                grounding_map=grounding_map,
            )
        )
    else:
        findings.append(
            _make_finding(
                rule_code="REQ_GRAND_TOTAL",
                field_path="totals.grand_total",
                severity="error",
                status="failed",
                message="Grand total is missing.",
                grounding_map=grounding_map,
            )
        )

    # Taxable total reconciliation
    line_taxables = [item.taxable_value for item in proposal.line_items]
    if (
        totals.taxable_total is not None
        and line_taxables
        and all(v is not None for v in line_taxables)
    ):
        expected_taxable_total = _quantize_money(
            sum((v for v in line_taxables if v is not None), Decimal("0"))
        )
        actual_taxable_total = _quantize_money(totals.taxable_total)
        ev_paths = ("totals.taxable_total",) + tuple(
            f"line_items[{i}].taxable_value" for i in range(len(proposal.line_items))
        )
        if abs(expected_taxable_total - actual_taxable_total) <= ARITHMETIC_TOLERANCE:
            findings.append(
                _make_finding(
                    rule_code="INV_TAXABLE_TOTAL_RECONCILE",
                    field_path="totals.taxable_total",
                    severity="error",
                    status="passed",
                    message="Sum of line-item taxable values reconciles with taxable total.",
                    actual_value=str(actual_taxable_total),
                    expected_value=str(expected_taxable_total),
                    grounding_map=grounding_map,
                    evidence_paths=ev_paths,
                )
            )
        else:
            findings.append(
                _make_finding(
                    rule_code="INV_TAXABLE_TOTAL_RECONCILE",
                    field_path="totals.taxable_total",
                    severity="error",
                    status="failed",
                    message="Sum of line-item taxable values does not match taxable total.",
                    actual_value=str(actual_taxable_total),
                    expected_value=str(expected_taxable_total),
                    grounding_map=grounding_map,
                    evidence_paths=ev_paths,
                )
            )
    else:
        findings.append(
            _make_finding(
                rule_code="INV_TAXABLE_TOTAL_RECONCILE",
                field_path="totals.taxable_total",
                severity="error",
                status="not_evaluated",
                message="Taxable total or line taxable values missing; reconciliation skipped.",
                grounding_map=grounding_map,
            )
        )

    # Tax totals reconciliation (CGST, SGST, IGST, Cess)
    for attr_name, total_val, rule_code in (
        ("cgst_amount", totals.cgst_total, "INV_CGST_TOTAL_RECONCILE"),
        ("sgst_amount", totals.sgst_total, "INV_SGST_TOTAL_RECONCILE"),
        ("igst_amount", totals.igst_total, "INV_IGST_TOTAL_RECONCILE"),
        ("cess_amount", totals.cess_total, "INV_CESS_TOTAL_RECONCILE"),
    ):
        total_path = f"totals.{rule_code.split('_')[1].lower()}_total"
        line_vals = [getattr(item, attr_name) for item in proposal.line_items]
        if total_val is not None and any(v is not None for v in line_vals):
            expected_sum = _quantize_money(
                sum((v for v in line_vals if v is not None), Decimal("0"))
            )
            actual_sum = _quantize_money(total_val)
            ev_paths = (total_path,) + tuple(
                f"line_items[{i}].{attr_name}" for i in range(len(proposal.line_items))
            )
            if abs(expected_sum - actual_sum) <= ARITHMETIC_TOLERANCE:
                findings.append(
                    _make_finding(
                        rule_code=rule_code,
                        field_path=total_path,
                        severity="error",
                        status="passed",
                        message=f"Line-item {attr_name} sum reconciles with {total_path}.",
                        actual_value=str(actual_sum),
                        expected_value=str(expected_sum),
                        grounding_map=grounding_map,
                        evidence_paths=ev_paths,
                    )
                )
            else:
                findings.append(
                    _make_finding(
                        rule_code=rule_code,
                        field_path=total_path,
                        severity="error",
                        status="failed",
                        message=f"Line-item {attr_name} sum does not match {total_path}.",
                        actual_value=str(actual_sum),
                        expected_value=str(expected_sum),
                        grounding_map=grounding_map,
                        evidence_paths=ev_paths,
                    )
                )
        else:
            findings.append(
                _make_finding(
                    rule_code=rule_code,
                    field_path=total_path,
                    severity="error",
                    status="not_evaluated",
                    message=f"Insufficient data to reconcile {total_path}.",
                    grounding_map=grounding_map,
                    evidence_paths=(total_path,),
                )
            )

    # Invoice-level IGST vs CGST/SGST consistency
    inv_pos_igst = totals.igst_total is not None and totals.igst_total > Decimal("0")
    inv_pos_cgst = totals.cgst_total is not None and totals.cgst_total > Decimal("0")
    inv_pos_sgst = totals.sgst_total is not None and totals.sgst_total > Decimal("0")
    if inv_pos_igst and (inv_pos_cgst or inv_pos_sgst):
        findings.append(
            _make_finding(
                rule_code="INV_TAX_COMPONENT_CONSISTENCY",
                field_path="totals",
                severity="error",
                status="failed",
                message="Invoice totals have contradictory positive IGST and CGST/SGST.",
                grounding_map=grounding_map,
                evidence_paths=("totals.cgst_total", "totals.sgst_total", "totals.igst_total"),
            )
        )
    elif any(v is not None for v in (totals.cgst_total, totals.sgst_total, totals.igst_total)):
        findings.append(
            _make_finding(
                rule_code="INV_TAX_COMPONENT_CONSISTENCY",
                field_path="totals",
                severity="error",
                status="passed",
                message="Invoice tax totals do not mix positive IGST with CGST/SGST.",
                grounding_map=grounding_map,
                evidence_paths=("totals.cgst_total", "totals.sgst_total", "totals.igst_total"),
            )
        )
    else:
        findings.append(
            _make_finding(
                rule_code="INV_TAX_COMPONENT_CONSISTENCY",
                field_path="totals",
                severity="error",
                status="not_evaluated",
                message="No invoice-level GST totals present.",
                grounding_map=grounding_map,
                evidence_paths=(),
            )
        )

    # Grand total reconciliation
    if totals.grand_total is not None and totals.taxable_total is not None:
        expected_grand = _quantize_money(
            totals.taxable_total
            + (totals.cgst_total or Decimal("0"))
            + (totals.sgst_total or Decimal("0"))
            + (totals.igst_total or Decimal("0"))
            + (totals.cess_total or Decimal("0"))
            + (totals.round_off or Decimal("0"))
        )
        actual_grand = _quantize_money(totals.grand_total)
        ev_paths = (
            "totals.taxable_total",
            "totals.cgst_total",
            "totals.sgst_total",
            "totals.igst_total",
            "totals.cess_total",
            "totals.round_off",
            "totals.grand_total",
        )
        if abs(expected_grand - actual_grand) <= ARITHMETIC_TOLERANCE:
            findings.append(
                _make_finding(
                    rule_code="INV_GRAND_TOTAL_RECONCILE",
                    field_path="totals.grand_total",
                    severity="error",
                    status="passed",
                    message="Calculated invoice total reconciles with reported grand total.",
                    actual_value=str(actual_grand),
                    expected_value=str(expected_grand),
                    grounding_map=grounding_map,
                    evidence_paths=ev_paths,
                )
            )
        else:
            findings.append(
                _make_finding(
                    rule_code="INV_GRAND_TOTAL_RECONCILE",
                    field_path="totals.grand_total",
                    severity="error",
                    status="failed",
                    message="Calculated invoice total does not match reported grand total.",
                    actual_value=str(actual_grand),
                    expected_value=str(expected_grand),
                    grounding_map=grounding_map,
                    evidence_paths=ev_paths,
                )
            )
    else:
        findings.append(
            _make_finding(
                rule_code="INV_GRAND_TOTAL_RECONCILE",
                field_path="totals.grand_total",
                severity="error",
                status="not_evaluated",
                message="Taxable total or grand total missing; grand-total reconciliation skipped.",
                grounding_map=grounding_map,
            )
        )

    passed_count = sum(1 for f in findings if f.status == "passed")
    failed_error_count = sum(1 for f in findings if f.status == "failed" and f.severity == "error")
    failed_warning_count = sum(
        1 for f in findings if f.status == "failed" and f.severity == "warning"
    )
    not_evaluated_count = sum(1 for f in findings if f.status == "not_evaluated")

    overall_status: OverallValidationStatus
    if failed_error_count > 0:
        overall_status = "invalid"
    elif failed_warning_count > 0:
        overall_status = "valid_with_warnings"
    else:
        overall_status = "valid"

    return DocumentValidationResultData(
        document_id=grounding.document_id,
        extraction_schema_version=proposal.schema_version,
        grounding_schema_version=grounding.schema_version,
        arithmetic_tolerance=str(ARITHMETIC_TOLERANCE),
        findings=findings,
        summary=ValidationSummary(
            total_checks=len(findings),
            passed_count=passed_count,
            failed_error_count=failed_error_count,
            failed_warning_count=failed_warning_count,
            not_evaluated_count=not_evaluated_count,
            overall_status=overall_status,
        ),
    )
