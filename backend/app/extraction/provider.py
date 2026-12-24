from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

from app.extraction.schemas import EXTRACTION_SCHEMA_VERSION, ExtractedInvoiceProposal
from app.preprocessing.schemas import PreprocessedDocument


class ExtractionError(Exception):
    """Base error for structured invoice extraction."""


class TransientExtractionError(ExtractionError):
    """Retryable extraction failure (timeout, connection error, unconfigured provider)."""


class PermanentExtractionError(ExtractionError):
    """Non-retryable extraction failure."""


@dataclass(frozen=True)
class ExtractionRequest:
    """Input passed to an ExtractionProvider."""

    document_id: uuid.UUID
    org_id: uuid.UUID
    mime_type: str
    preprocessed: PreprocessedDocument
    schema_version: str = EXTRACTION_SCHEMA_VERSION


@dataclass(frozen=True)
class ExtractionProviderResponse:
    """Typed provider output pairing raw provider text with validated proposal."""

    provider_name: str
    model_name: str
    raw_response_text: str
    proposal: ExtractedInvoiceProposal


class ExtractionProvider(Protocol):
    """Replaceable structured invoice extraction provider interface."""

    def extract(self, request: ExtractionRequest) -> ExtractionProviderResponse:
        """Produce a structured invoice proposal from preprocessed document content."""
