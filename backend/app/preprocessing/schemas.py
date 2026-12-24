from __future__ import annotations

import math
import uuid
from typing import Literal

from pydantic import BaseModel, Field, model_validator

PREPROCESSING_SCHEMA_VERSION = "1.0"
COORDINATE_SYSTEM = "normalized_top_left_0_1"


class PreprocessingError(Exception):
    """Base error for document preprocessing."""


class PermanentPreprocessingError(PreprocessingError):
    """Non-retryable preprocessing failure (corrupt, encrypted, unsupported, oversized)."""


class TransientPreprocessingError(PreprocessingError):
    """Retryable preprocessing failure (OCR timeout, missing/unavailable engine)."""


class OcrEngineUnavailableError(TransientPreprocessingError):
    """Raised when the local OCR executable is missing or cannot be started."""


class OcrExecutionError(TransientPreprocessingError):
    """Raised when the OCR engine fails, times out, or produces malformed output."""


class BoundingBox(BaseModel):
    """Normalized page-relative bounding box with origin at top-left, range [0.0, 1.0]."""

    x0: float = Field(ge=0.0, le=1.0)
    y0: float = Field(ge=0.0, le=1.0)
    x1: float = Field(ge=0.0, le=1.0)
    y1: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_bounds(self) -> BoundingBox:
        for val in (self.x0, self.y0, self.x1, self.y1):
            if not math.isfinite(val):
                raise ValueError("Bounding box coordinates must be finite numbers.")
        if self.x0 > self.x1:
            raise ValueError("Bounding box x0 must be <= x1.")
        if self.y0 > self.y1:
            raise ValueError("Bounding box y0 must be <= y1.")
        return self


class PreprocessedWord(BaseModel):
    """Single word token with normalized page-relative bounding box."""

    text: str = Field(min_length=1)
    bbox: BoundingBox
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    page_index: int = Field(ge=0)


class PreprocessedPage(BaseModel):
    """Normalized page representation independent of text-layer vs OCR origin."""

    page_index: int = Field(ge=0)
    width: float = Field(gt=0.0)
    height: float = Field(gt=0.0)
    coordinate_system: str = COORDINATE_SYSTEM
    processing_path: Literal["text_layer", "ocr", "empty"]
    text: str
    words: list[PreprocessedWord]
    warnings: list[str] = Field(default_factory=list)


class PreprocessedDocument(BaseModel):
    """Versioned normalized preprocessing output for downstream extraction/grounding."""

    schema_version: str = PREPROCESSING_SCHEMA_VERSION
    document_id: uuid.UUID
    mime_type: str
    processing_path: Literal["text_layer", "ocr", "mixed", "empty"]
    page_count: int = Field(ge=1)
    status: Literal["succeeded", "succeeded_with_warnings"]
    warnings: list[str] = Field(default_factory=list)
    pages: list[PreprocessedPage]
