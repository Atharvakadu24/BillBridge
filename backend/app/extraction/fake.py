from __future__ import annotations

from app.extraction.provider import (
    ExtractionProviderResponse,
    ExtractionRequest,
)
from app.extraction.schemas import ExtractedInvoiceProposal


class FakeExtractionProvider:
    """Deterministic extraction provider for unit and PostgreSQL integration tests."""

    provider_name = "fake"

    def __init__(
        self,
        *,
        proposal: ExtractedInvoiceProposal | None = None,
        model_name: str = "fake-invoice-v1",
        error: Exception | None = None,
    ) -> None:
        self._proposal = proposal or ExtractedInvoiceProposal()
        self._model_name = model_name
        self._error = error
        self.calls: list[ExtractionRequest] = []

    def extract(self, request: ExtractionRequest) -> ExtractionProviderResponse:
        self.calls.append(request)
        if self._error is not None:
            raise self._error
        raw_text = self._proposal.model_dump_json()
        return ExtractionProviderResponse(
            provider_name=self.provider_name,
            model_name=self._model_name,
            raw_response_text=raw_text,
            proposal=self._proposal,
        )
