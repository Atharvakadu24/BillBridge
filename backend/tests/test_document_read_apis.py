from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.documents.service import build_content_disposition, sanitize_job_error
from app.grounding.schemas import (
    DocumentGroundingResultData,
    FieldGroundingResult,
    GroundingCandidate,
    GroundingSummary,
)
from app.invoices.service import (
    GroundingArtifactInvalidError,
    GroundingArtifactNotFoundError,
    get_invoice_grounding,
)
from app.models.document import DocumentGroundingResult
from app.models.invoice import Invoice
from app.preprocessing.schemas import BoundingBox
from app.storage.local import LocalStorageBackend

pytestmark = pytest.mark.unit


def test_sanitize_job_error_redacts_paths_and_collapses_lines() -> None:
    raw = "OSError at C:\\Users\\secret\\file.pdf\nLine 2 /orgs/123/clients/456/doc.pdf"
    sanitized = sanitize_job_error(raw)
    assert sanitized is not None
    assert "C:\\Users" not in sanitized
    assert "/orgs/123" not in sanitized
    assert "[redacted-path]" in sanitized
    assert "\n" not in sanitized


def test_build_content_disposition_strips_unsafe_characters() -> None:
    header = build_content_disposition('inv";\r\nEvil\\Name.pdf')
    assert "\r" not in header
    assert "\n" not in header
    assert header.startswith('inline; filename="')
    assert "filename*=UTF-8''" in header


def test_get_invoice_grounding_validates_artifact_and_handles_errors(tmp_path: Path) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=1024 * 1024)
    org_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    inv_id = uuid.uuid4()
    grounding_id = uuid.uuid4()

    artifact = DocumentGroundingResultData(
        document_id=doc_id,
        extraction_schema_version="1.0",
        preprocessing_schema_version="1.0",
        fields=[
            FieldGroundingResult(
                field_path="totals.grand_total",
                proposed_value="45548.00",
                status="grounded",
                matched_text="45,548.00",
                page_index=0,
                bboxes=[BoundingBox(x0=0.68, y0=0.78, x1=0.92, y1=0.83)],
                ocr_confidence=0.94,
                match_method="normalized",
                candidates=[
                    GroundingCandidate(
                        matched_text="45,548.00",
                        page_index=0,
                        bboxes=[BoundingBox(x0=0.68, y0=0.78, x1=0.92, y1=0.83)],
                        ocr_confidence=0.94,
                        match_method="normalized",
                        similarity=1.0,
                    )
                ],
            )
        ],
        summary=GroundingSummary(
            total_fields=1,
            grounded_count=1,
            ambiguous_count=0,
            ungrounded_count=0,
            missing_count=0,
        ),
    )
    key = f"orgs/{org_id}/grounding/{grounding_id}.json"
    storage.save_bytes(artifact.model_dump_json().encode("utf-8"), storage_key=key)

    invoice = Invoice(
        id=inv_id,
        org_id=org_id,
        document_id=doc_id,
        grounding_result_id=grounding_id,
    )
    grounding_row = DocumentGroundingResult(
        id=grounding_id,
        org_id=org_id,
        document_id=doc_id,
        artifact_storage_key=key,
    )

    session = MagicMock()
    session.execute.return_value.scalar_one_or_none.side_effect = [invoice, grounding_row]

    _, _, loaded = get_invoice_grounding(session, org_id=org_id, invoice_id=inv_id, storage=storage)
    assert loaded.fields[0].field_path == "totals.grand_total"
    assert loaded.fields[0].bboxes[0].x0 == 0.68

    # Missing file in storage
    storage.delete(key)
    session.execute.return_value.scalar_one_or_none.side_effect = [invoice, grounding_row]
    with pytest.raises(GroundingArtifactNotFoundError):
        get_invoice_grounding(session, org_id=org_id, invoice_id=inv_id, storage=storage)

    # Corrupt JSON / invalid schema
    storage.save_bytes(b'{"bad": "schema"}', storage_key=key)
    session.execute.return_value.scalar_one_or_none.side_effect = [invoice, grounding_row]
    with pytest.raises(GroundingArtifactInvalidError):
        get_invoice_grounding(session, org_id=org_id, invoice_id=inv_id, storage=storage)
