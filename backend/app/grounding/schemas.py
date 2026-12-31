from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.preprocessing.schemas import BoundingBox

GROUNDING_SCHEMA_VERSION = "1.0"

GroundingStatus = Literal["grounded", "ambiguous", "ungrounded", "missing"]
MatchMethod = Literal["exact", "normalized", "fuzzy", "none"]


class GroundingCandidate(BaseModel):
    """Single OCR evidence span matching a proposed field value."""

    model_config = ConfigDict(extra="forbid")

    matched_text: str = Field(min_length=1)
    page_index: int = Field(ge=0)
    bboxes: list[BoundingBox] = Field(min_length=1)
    ocr_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    match_method: Literal["exact", "normalized", "fuzzy"]
    similarity: float = Field(ge=0.0, le=1.0)


class FieldGroundingResult(BaseModel):
    """Field-level OCR grounding evidence for one extracted proposal field."""

    model_config = ConfigDict(extra="forbid")

    field_path: str = Field(min_length=1)
    proposed_value: str | None = None
    status: GroundingStatus
    matched_text: str | None = None
    page_index: int | None = Field(default=None, ge=0)
    bboxes: list[BoundingBox] = Field(default_factory=list)
    ocr_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    match_method: MatchMethod = "none"
    ambiguity_reason: str | None = None
    candidates: list[GroundingCandidate] = Field(default_factory=list)


class GroundingSummary(BaseModel):
    """Aggregate counts across all evaluated proposal fields."""

    model_config = ConfigDict(extra="forbid")

    total_fields: int = Field(ge=0)
    grounded_count: int = Field(ge=0)
    ambiguous_count: int = Field(ge=0)
    ungrounded_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)


class DocumentGroundingResultData(BaseModel):
    """Versioned field-level grounding artifact for an extracted invoice proposal."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = GROUNDING_SCHEMA_VERSION
    document_id: uuid.UUID
    extraction_schema_version: str = Field(min_length=1)
    preprocessing_schema_version: str = Field(min_length=1)
    fields: list[FieldGroundingResult] = Field(default_factory=list)
    summary: GroundingSummary
