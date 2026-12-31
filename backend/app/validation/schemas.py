from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.grounding.schemas import GroundingStatus
from app.preprocessing.schemas import BoundingBox

VALIDATION_SCHEMA_VERSION = "1.0"
ARITHMETIC_TOLERANCE = Decimal("0.01")

ValidationSeverity = Literal["error", "warning", "info"]
ValidationStatus = Literal["passed", "failed", "not_evaluated"]
OverallValidationStatus = Literal["valid", "valid_with_warnings", "invalid"]


class EvidenceReference(BaseModel):
    """Reference to OCR grounding evidence for a validated field."""

    model_config = ConfigDict(extra="forbid")

    field_path: str = Field(min_length=1)
    grounding_status: GroundingStatus
    page_index: int | None = Field(default=None, ge=0)
    bboxes: list[BoundingBox] = Field(default_factory=list)
    ocr_confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class ValidationFinding(BaseModel):
    """Single deterministic validation rule outcome with optional evidence links."""

    model_config = ConfigDict(extra="forbid")

    rule_code: str = Field(min_length=1)
    field_path: str = Field(min_length=1)
    severity: ValidationSeverity
    status: ValidationStatus
    message: str = Field(min_length=1)
    actual_value: str | None = None
    expected_value: str | None = None
    evidence_refs: list[EvidenceReference] = Field(default_factory=list)


class ValidationSummary(BaseModel):
    """Aggregate counts and overall deterministic validation outcome."""

    model_config = ConfigDict(extra="forbid")

    total_checks: int = Field(ge=0)
    passed_count: int = Field(ge=0)
    failed_error_count: int = Field(ge=0)
    failed_warning_count: int = Field(ge=0)
    not_evaluated_count: int = Field(ge=0)
    overall_status: OverallValidationStatus


class DocumentValidationResultData(BaseModel):
    """Versioned validation artifact for an extracted and grounded invoice proposal."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = VALIDATION_SCHEMA_VERSION
    document_id: uuid.UUID
    extraction_schema_version: str = Field(min_length=1)
    grounding_schema_version: str = Field(min_length=1)
    arithmetic_tolerance: str = str(ARITHMETIC_TOLERANCE)
    findings: list[ValidationFinding] = Field(default_factory=list)
    summary: ValidationSummary
