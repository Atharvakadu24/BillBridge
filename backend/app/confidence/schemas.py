from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.grounding.schemas import GroundingStatus, MatchMethod

CONFIDENCE_SCHEMA_VERSION = "1.0"
ROUTING_POLICY_VERSION = "1.0"

RoutingOutcome = Literal[
    "auto_approval_eligible",
    "manual_review_required",
    "incomplete_or_high_risk",
]
SignalStatus = Literal["available", "unavailable"]


class FieldConfidenceSignal(BaseModel):
    """Single traceable signal contributing to a field confidence score."""

    model_config = ConfigDict(extra="forbid")

    signal_name: str = Field(min_length=1)
    status: SignalStatus
    value: str | None = None
    impact: Decimal
    detail: str = Field(min_length=1)


class FieldConfidenceResult(BaseModel):
    """Deterministic heuristic confidence result for one extracted field."""

    model_config = ConfigDict(extra="forbid")

    field_path: str = Field(min_length=1)
    score: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))
    grounding_status: GroundingStatus
    match_method: MatchMethod
    ocr_confidence: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))
    validation_failed_errors: int = Field(default=0, ge=0)
    validation_failed_warnings: int = Field(default=0, ge=0)
    attempt_agreement: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))
    signals: list[FieldConfidenceSignal] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class InvoiceConfidenceSummary(BaseModel):
    """Aggregate confidence statistics across evaluated invoice fields."""

    model_config = ConfigDict(extra="forbid")

    evaluated_field_count: int = Field(ge=0)
    missing_field_count: int = Field(ge=0)
    mean_field_score: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))
    min_field_score: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))
    required_min_score: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))


class RoutingDecision(BaseModel):
    """Invoice-level review routing outcome; eligibility is never actual approval."""

    model_config = ConfigDict(extra="forbid")

    policy_version: Literal["1.0"] = ROUTING_POLICY_VERSION
    outcome: RoutingOutcome
    auto_approval_eligible: bool
    approved: Literal[False] = False
    blocking_reasons: list[str] = Field(default_factory=list)
    warning_reasons: list[str] = Field(default_factory=list)
    rationale: str = Field(min_length=1)


class DocumentConfidenceResultData(BaseModel):
    """Versioned confidence and review-routing artifact for a processed invoice."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = CONFIDENCE_SCHEMA_VERSION
    document_id: uuid.UUID
    extraction_schema_version: str = Field(min_length=1)
    grounding_schema_version: str = Field(min_length=1)
    validation_schema_version: str = Field(min_length=1)
    field_scores: list[FieldConfidenceResult] = Field(default_factory=list)
    summary: InvoiceConfidenceSummary
    routing: RoutingDecision
