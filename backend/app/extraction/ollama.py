from __future__ import annotations

import json
import urllib.error
import urllib.request
from decimal import Decimal

from pydantic import ValidationError

from app.extraction.provider import (
    ExtractionProviderResponse,
    ExtractionRequest,
    TransientExtractionError,
)
from app.extraction.schemas import ExtractedInvoiceProposal

_MAX_OLLAMA_RESPONSE_BYTES = 1_048_576

_SYSTEM_PROMPT = (
    "You are a strict invoice data extraction engine. "
    "Extract only values explicitly present in the provided invoice text. "
    "Use null for any missing or uncertain field; never invent or calculate missing values. "
    "Use ISO dates (YYYY-MM-DD) and numeric strings/numbers for amounts. "
    "Respond strictly matching the requested JSON schema."
)


def build_extraction_prompt(request: ExtractionRequest) -> str:
    """Construct a compact text-and-page prompt from PreprocessedDocument."""
    page_sections: list[str] = []
    for page in request.preprocessed.pages:
        page_sections.append(f"--- Page {page.page_index + 1} ---\n{page.text}")
    return "\n\n".join(page_sections)


class OllamaExtractionProvider:
    """Local Ollama-compatible structured JSON extraction provider using stdlib urllib."""

    provider_name = "ollama"

    def __init__(
        self,
        *,
        base_url: str,
        model_name: str,
        timeout_seconds: float = 60.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model_name = model_name.strip()
        self._timeout_seconds = timeout_seconds

    def extract(self, request: ExtractionRequest) -> ExtractionProviderResponse:
        if not self._model_name:
            raise TransientExtractionError("OLLAMA_MODEL is not configured.")

        payload = {
            "model": self._model_name,
            "stream": False,
            "format": ExtractedInvoiceProposal.model_json_schema(),
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": build_extraction_prompt(request)},
            ],
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url=f"{self._base_url}/api/chat",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=self._timeout_seconds) as resp:
                raw_http_bytes = resp.read(_MAX_OLLAMA_RESPONSE_BYTES + 1)
        except TimeoutError as exc:
            raise TransientExtractionError("Ollama extraction request timed out.") from exc
        except urllib.error.HTTPError as exc:
            raise TransientExtractionError(f"Ollama returned HTTP {exc.code}.") from exc
        except urllib.error.URLError as exc:
            raise TransientExtractionError("Failed to connect to Ollama service.") from exc

        if len(raw_http_bytes) > _MAX_OLLAMA_RESPONSE_BYTES:
            raise TransientExtractionError(
                "Ollama extraction response exceeded maximum allowed size."
            )
        raw_http_body = raw_http_bytes.decode("utf-8", errors="replace")

        try:
            envelope = json.loads(raw_http_body)
            raw_content = envelope["message"]["content"]
            if not isinstance(raw_content, str):
                raise TypeError("Ollama message.content must be a JSON string.")
            parsed_json = json.loads(
                raw_content,
                parse_float=Decimal,
                parse_int=Decimal,
            )
            proposal = ExtractedInvoiceProposal.model_validate(parsed_json)
        except (KeyError, TypeError, json.JSONDecodeError, ValidationError) as exc:
            raise TransientExtractionError("Invalid structured JSON returned by Ollama.") from exc

        return ExtractionProviderResponse(
            provider_name=self.provider_name,
            model_name=self._model_name,
            raw_response_text=raw_content,
            proposal=proposal,
        )
