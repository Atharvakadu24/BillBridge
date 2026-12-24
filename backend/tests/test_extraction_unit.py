from __future__ import annotations

import datetime as dt
import io
import json
import urllib.error
import uuid
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.config import ExtractionSettings
from app.extraction.fake import FakeExtractionProvider
from app.extraction.ollama import _MAX_OLLAMA_RESPONSE_BYTES, OllamaExtractionProvider
from app.extraction.provider import ExtractionRequest, TransientExtractionError
from app.extraction.schemas import (
    EXTRACTION_SCHEMA_VERSION,
    ExtractedInvoiceProposal,
    InvoiceHeader,
    InvoiceLineItem,
    InvoiceTotals,
)
from app.preprocessing.schemas import PreprocessedDocument, PreprocessedPage

pytestmark = pytest.mark.unit


def _sample_preprocessed(doc_id: uuid.UUID | None = None) -> PreprocessedDocument:
    resolved_id = doc_id or uuid.uuid4()
    return PreprocessedDocument(
        document_id=resolved_id,
        mime_type="application/pdf",
        processing_path="text_layer",
        page_count=1,
        status="succeeded",
        pages=[
            PreprocessedPage(
                page_index=0,
                width=595.0,
                height=842.0,
                processing_path="text_layer",
                text="TAX INVOICE\nSynthetic Seller Pvt Ltd\nTotal: 1180.00",
                words=[],
            )
        ],
    )


def _sample_request() -> ExtractionRequest:
    doc_id = uuid.uuid4()
    return ExtractionRequest(
        document_id=doc_id,
        org_id=uuid.uuid4(),
        mime_type="application/pdf",
        preprocessed=_sample_preprocessed(doc_id),
    )


def _sample_proposal_payload() -> dict[str, Any]:
    return {
        "schema_version": EXTRACTION_SCHEMA_VERSION,
        "header": {
            "supplier_name": "Synthetic Seller Pvt Ltd",
            "supplier_gstin": "29ABCDE1234F1Z5",
            "buyer_name": "Synthetic Buyer LLP",
            "buyer_gstin": None,
            "invoice_number": "INV-2026-001",
            "invoice_date": "2026-04-01",
            "place_of_supply": "29-Karnataka",
        },
        "line_items": [
            {
                "description": "Cloud Accounting Subscription",
                "hsn_sac_code": "998314",
                "quantity": "1",
                "unit": "NOS",
                "rate": "1000.00",
                "taxable_value": "1000.00",
                "tax_rate": "18.00",
                "cgst_amount": "90.00",
                "sgst_amount": "90.00",
                "igst_amount": None,
                "cess_amount": None,
            },
            {
                "description": "Onboarding Fee",
                "hsn_sac_code": "998311",
                "quantity": "2",
                "unit": "HRS",
                "rate": "250.00",
                "taxable_value": "500.00",
                "tax_rate": "18.00",
                "cgst_amount": "45.00",
                "sgst_amount": "45.00",
                "igst_amount": None,
                "cess_amount": None,
            },
        ],
        "totals": {
            "taxable_total": "1500.00",
            "cgst_total": "135.00",
            "sgst_total": "135.00",
            "igst_total": None,
            "cess_total": None,
            "round_off": "0.00",
            "grand_total": "1770.00",
            "currency": "INR",
        },
    }


def test_extraction_settings_from_env_defaults_and_validation() -> None:
    defaults = ExtractionSettings.from_env({})
    assert defaults.provider == "ollama"
    assert defaults.ollama_base_url == "http://127.0.0.1:11434"
    assert defaults.ollama_model == ""
    assert defaults.ollama_timeout_seconds == 60.0

    custom = ExtractionSettings.from_env(
        {
            "EXTRACTION_PROVIDER": "none",
            "OLLAMA_BASE_URL": "http://localhost:11434/",
            "OLLAMA_MODEL": "qwen2.5:7b-instruct",
            "OLLAMA_TIMEOUT_SECONDS": "30",
        }
    )
    assert custom.provider == "none"
    assert custom.ollama_base_url == "http://localhost:11434"
    assert custom.ollama_model == "qwen2.5:7b-instruct"
    assert custom.ollama_timeout_seconds == 30.0

    with pytest.raises(ValueError, match="EXTRACTION_PROVIDER"):
        ExtractionSettings.from_env({"EXTRACTION_PROVIDER": "openai"})

    with pytest.raises(ValueError, match="OLLAMA_BASE_URL"):
        ExtractionSettings.from_env({"OLLAMA_BASE_URL": "ftp://localhost:11434"})

    with pytest.raises(ValueError, match="OLLAMA_TIMEOUT_SECONDS"):
        ExtractionSettings.from_env({"OLLAMA_TIMEOUT_SECONDS": "0"})


def test_extracted_invoice_proposal_validates_decimals_dates_and_nulls() -> None:
    proposal = ExtractedInvoiceProposal.model_validate(_sample_proposal_payload())
    assert proposal.schema_version == EXTRACTION_SCHEMA_VERSION
    assert proposal.header.invoice_date == dt.date(2026, 4, 1)
    assert proposal.header.buyer_gstin is None
    assert len(proposal.line_items) == 2
    assert proposal.line_items[0].rate == Decimal("1000.00")
    assert proposal.line_items[0].igst_amount is None
    assert proposal.totals.grand_total == Decimal("1770.00")
    assert proposal.totals.round_off == Decimal("0.00")
    assert proposal.totals.igst_total is None


def test_extracted_invoice_proposal_rejects_extra_fields_bad_dates_and_bad_decimals() -> None:
    bad_extra = _sample_proposal_payload()
    bad_extra["approval_status"] = "approved"
    with pytest.raises(ValidationError):
        ExtractedInvoiceProposal.model_validate(bad_extra)

    bad_header_extra = _sample_proposal_payload()
    bad_header_extra["header"]["unexpected"] = "value"
    with pytest.raises(ValidationError):
        ExtractedInvoiceProposal.model_validate(bad_header_extra)

    bad_date = _sample_proposal_payload()
    bad_date["header"]["invoice_date"] = "01-04-2026"
    with pytest.raises(ValidationError):
        ExtractedInvoiceProposal.model_validate(bad_date)

    bad_nan = _sample_proposal_payload()
    bad_nan["totals"]["grand_total"] = "NaN"
    with pytest.raises(ValidationError):
        ExtractedInvoiceProposal.model_validate(bad_nan)

    bad_precision = _sample_proposal_payload()
    bad_precision["totals"]["grand_total"] = "1.1234567"
    with pytest.raises(ValidationError):
        ExtractedInvoiceProposal.model_validate(bad_precision)

    bad_magnitude = _sample_proposal_payload()
    bad_magnitude["totals"]["grand_total"] = "1e20"
    with pytest.raises(ValidationError):
        ExtractedInvoiceProposal.model_validate(bad_magnitude)

    valid_negative = _sample_proposal_payload()
    valid_negative["totals"]["round_off"] = "-0.45"
    valid_negative["totals"]["grand_total"] = "999999999999.999999"
    parsed_valid = ExtractedInvoiceProposal.model_validate(valid_negative)
    assert parsed_valid.totals.round_off == Decimal("-0.45")
    assert parsed_valid.totals.grand_total == Decimal("999999999999.999999")


def test_fake_extraction_provider_returns_proposal_or_raises() -> None:
    request = _sample_request()
    custom_proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(supplier_name="Fake Supplier"),
        line_items=[InvoiceLineItem(description="Item A", taxable_value=Decimal("100.00"))],
        totals=InvoiceTotals(grand_total=Decimal("100.00")),
    )
    provider = FakeExtractionProvider(proposal=custom_proposal, model_name="fake-v2")
    response = provider.extract(request)
    assert response.provider_name == "fake"
    assert response.model_name == "fake-v2"
    assert response.proposal == custom_proposal

    failing = FakeExtractionProvider(error=TransientExtractionError("simulated outage"))
    with pytest.raises(TransientExtractionError, match="simulated outage"):
        failing.extract(request)


class _DummyHTTPResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, amt: int | None = None) -> bytes:
        if amt is None:
            return self._body
        return self._body[:amt]

    def __enter__(self) -> _DummyHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_ollama_provider_extracts_valid_decimal_proposal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proposal_json = json.dumps(_sample_proposal_payload())
    outer_response = json.dumps(
        {"message": {"role": "assistant", "content": proposal_json}}
    ).encode("utf-8")
    captured_requests: list[dict[str, Any]] = []

    def _fake_urlopen(req: Any, timeout: float) -> _DummyHTTPResponse:
        captured_requests.append(
            {
                "url": req.full_url,
                "timeout": timeout,
                "body": json.loads(req.data.decode("utf-8")),
            }
        )
        return _DummyHTTPResponse(outer_response)

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)

    provider = OllamaExtractionProvider(
        base_url="http://127.0.0.1:11434",
        model_name="qwen2.5:7b-instruct",
        timeout_seconds=15.0,
    )
    result = provider.extract(_sample_request())

    assert result.provider_name == "ollama"
    assert result.model_name == "qwen2.5:7b-instruct"
    assert result.proposal.totals.grand_total == Decimal("1770.00")
    assert result.proposal.line_items[0].rate == Decimal("1000.00")
    assert len(captured_requests) == 1
    assert captured_requests[0]["url"] == "http://127.0.0.1:11434/api/chat"
    assert captured_requests[0]["timeout"] == 15.0
    assert captured_requests[0]["body"]["stream"] is False
    assert captured_requests[0]["body"]["format"] == ExtractedInvoiceProposal.model_json_schema()


def test_ollama_provider_raises_transient_error_for_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _sample_request()

    unconfigured = OllamaExtractionProvider(
        base_url="http://127.0.0.1:11434",
        model_name="",
    )
    with pytest.raises(TransientExtractionError, match="OLLAMA_MODEL"):
        unconfigured.extract(request)

    provider = OllamaExtractionProvider(
        base_url="http://127.0.0.1:11434",
        model_name="qwen2.5:7b-instruct",
    )

    def _raise_timeout(*args: Any, **kwargs: Any) -> Any:
        raise TimeoutError("timed out")

    monkeypatch.setattr("urllib.request.urlopen", _raise_timeout)
    with pytest.raises(TransientExtractionError, match="timed out"):
        provider.extract(request)

    def _raise_url_error(*args: Any, **kwargs: Any) -> Any:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", _raise_url_error)
    with pytest.raises(TransientExtractionError, match="Failed to connect"):
        provider.extract(request)

    def _raise_http_error(*args: Any, **kwargs: Any) -> Any:
        raise urllib.error.HTTPError(
            url="http://127.0.0.1:11434/api/chat",
            code=503,
            msg="Service Unavailable",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b"busy"),
        )

    monkeypatch.setattr("urllib.request.urlopen", _raise_http_error)
    with pytest.raises(TransientExtractionError, match="HTTP 503"):
        provider.extract(request)

    bad_json_resp = json.dumps({"message": {"content": "not-json"}}).encode("utf-8")
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: _DummyHTTPResponse(bad_json_resp),
    )
    with pytest.raises(TransientExtractionError, match="Invalid structured JSON"):
        provider.extract(request)

    bad_schema_resp = json.dumps(
        {"message": {"content": json.dumps({"unexpected_field": 1})}}
    ).encode("utf-8")
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: _DummyHTTPResponse(bad_schema_resp),
    )
    with pytest.raises(TransientExtractionError, match="Invalid structured JSON"):
        provider.extract(request)


def test_ollama_provider_rejects_oversized_response_without_leaking_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    oversized = b'{"secret_invoice_leak": "' + (b"x" * (_MAX_OLLAMA_RESPONSE_BYTES + 64)) + b'"}'
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: _DummyHTTPResponse(oversized),
    )
    provider = OllamaExtractionProvider(
        base_url="http://127.0.0.1:11434",
        model_name="qwen2.5:7b-instruct",
    )
    with pytest.raises(TransientExtractionError, match="maximum allowed size") as exc_info:
        provider.extract(_sample_request())
    assert "secret_invoice_leak" not in str(exc_info.value)
    assert "xxxx" not in str(exc_info.value)


def test_build_extraction_provider_none_raises_transient_error() -> None:
    from app.worker.runner import build_extraction_provider

    provider = build_extraction_provider(ExtractionSettings(provider="none"))
    with pytest.raises(TransientExtractionError, match="disabled"):
        provider.extract(_sample_request())
