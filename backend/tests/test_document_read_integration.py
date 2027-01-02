from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.auth.dependencies import get_auth_settings, get_session_factory
from app.auth.router import router as auth_router
from app.clients.router import router as clients_router
from app.config import AuthSettings
from app.db.session import session_scope
from app.db.tenant import get_tenant_context, set_tenant_context
from app.documents.router import documents_read_router, get_storage_backend
from app.documents.router import router as documents_router
from app.grounding.schemas import (
    DocumentGroundingResultData,
    FieldGroundingResult,
    GroundingSummary,
)
from app.invoices.router import router as invoices_router
from app.models.document import (
    Document,
    DocumentExtractionResult,
    DocumentGroundingResult,
    DocumentPreprocessingResult,
)
from app.models.invoice import Invoice
from app.preprocessing.schemas import BoundingBox
from app.storage.local import LocalStorageBackend

pytestmark = pytest.mark.integration

_SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF"
_SAMPLE_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde"
)


@pytest.fixture()
def read_storage(tmp_path: Path) -> LocalStorageBackend:
    return LocalStorageBackend(root_dir=tmp_path, max_size_bytes=1024 * 1024)


@pytest.fixture()
def read_api(
    runtime_session_factory: sessionmaker[Session],
    migration_engine: Engine,
    read_storage: LocalStorageBackend,
) -> Iterator[TestClient]:
    from sqlalchemy import text

    test_app = FastAPI()
    test_app.include_router(auth_router)
    test_app.include_router(clients_router)
    test_app.include_router(documents_router)
    test_app.include_router(documents_read_router)
    test_app.include_router(invoices_router)
    test_app.dependency_overrides[get_session_factory] = lambda: runtime_session_factory
    test_app.dependency_overrides[get_auth_settings] = lambda: AuthSettings(
        environment="development",
        cookie_secure=False,
        session_ttl_seconds=3600,
    )
    test_app.dependency_overrides[get_storage_backend] = lambda: read_storage

    with TestClient(test_app) as client:
        yield client

    with migration_engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE sessions CASCADE"))


def _register_and_login(
    client: TestClient, *, email: str, org_name: str
) -> tuple[uuid.UUID, uuid.UUID, str]:
    suffix = uuid.uuid4().hex[:8]
    local, _, domain = email.partition("@")
    unique_email = f"{local}+{suffix}@{domain}"
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": unique_email,
            "password": "StrongPassword123!",
            "organization_name": f"{org_name} {suffix}",
            "full_name": "Test User",
        },
    )
    assert reg.status_code == 201
    user_id = uuid.UUID(reg.json()["user_id"])
    org_id = uuid.UUID(reg.json()["organization_id"])

    login = client.post(
        "/api/v1/auth/login",
        json={"email": unique_email, "password": "StrongPassword123!"},
    )
    assert login.status_code == 200
    csrf = client.cookies.get("billbridge_csrf")
    assert csrf is not None
    return user_id, org_id, csrf


def test_document_listing_detail_streaming_and_cross_tenant_isolation(
    read_api: TestClient,
    read_storage: LocalStorageBackend,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    _, org_a, csrf_a = _register_and_login(
        read_api, email="docread_a@example.com", org_name="DocRead Org A"
    )

    c1 = read_api.post(
        "/api/v1/clients",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={"name": "Client Alpha", "state_code": "29"},
    ).json()["id"]
    c2 = read_api.post(
        "/api/v1/clients",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={"name": "Client Beta", "state_code": "27"},
    ).json()["id"]

    up1 = read_api.post(
        f"/api/v1/clients/{c1}/documents",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        files={"file": ("inv_alpha.pdf", _SAMPLE_PDF, "application/pdf")},
    )
    assert up1.status_code == 201
    doc1_id = up1.json()["document_id"]

    up2 = read_api.post(
        f"/api/v1/clients/{c2}/documents",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        files={"file": ('tricky";name.png', _SAMPLE_PNG, "image/png")},
    )
    assert up2.status_code == 201
    doc2_id = up2.json()["document_id"]

    # List all documents (newest first)
    listed = read_api.get("/api/v1/documents", headers={"X-Org-Id": str(org_a)})
    assert listed.status_code == 200
    docs = listed.json()["documents"]
    assert [d["document_id"] for d in docs] == [doc2_id, doc1_id]
    assert "storage_key" not in docs[0]

    # Pagination
    page = read_api.get(
        "/api/v1/documents?limit=1&offset=1",
        headers={"X-Org-Id": str(org_a)},
    )
    assert page.status_code == 200
    assert [d["document_id"] for d in page.json()["documents"]] == [doc1_id]

    # Filter by client_id & job_status
    by_client = read_api.get(
        f"/api/v1/documents?client_id={c1}&job_status=queued",
        headers={"X-Org-Id": str(org_a)},
    )
    assert by_client.status_code == 200
    assert [d["document_id"] for d in by_client.json()["documents"]] == [doc1_id]

    # Detail endpoint
    detail = read_api.get(
        f"/api/v1/documents/{doc1_id}",
        headers={"X-Org-Id": str(org_a)},
    )
    assert detail.status_code == 200
    assert detail.json()["document_id"] == doc1_id
    assert "storage_key" not in detail.json()

    # Stream PDF & PNG
    pdf_res = read_api.get(
        f"/api/v1/documents/{doc1_id}/file",
        headers={"X-Org-Id": str(org_a)},
    )
    assert pdf_res.status_code == 200
    assert pdf_res.content == _SAMPLE_PDF
    assert pdf_res.headers["content-type"] == "application/pdf"
    assert pdf_res.headers["x-content-type-options"] == "nosniff"
    assert pdf_res.headers["cache-control"] == "private, no-store"

    png_res = read_api.get(
        f"/api/v1/documents/{doc2_id}/file",
        headers={"X-Org-Id": str(org_a)},
    )
    assert png_res.status_code == 200
    assert png_res.content == _SAMPLE_PNG
    assert '"' not in png_res.headers["content-disposition"].split('filename="')[1].split('";')[0]

    # Soft-delete doc1 -> hidden from list, detail, and stream
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a)
        assert get_tenant_context(session) == org_a
        doc_row = session.get(Document, uuid.UUID(doc1_id))
        assert doc_row is not None
        doc_row.deleted_at = datetime.now(UTC)

    assert (
        read_api.get(f"/api/v1/documents/{doc1_id}", headers={"X-Org-Id": str(org_a)}).status_code
        == 404
    )
    assert (
        read_api.get(
            f"/api/v1/documents/{doc1_id}/file", headers={"X-Org-Id": str(org_a)}
        ).status_code
        == 404
    )

    # Missing stored file on doc2 -> 404 without path leakage
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a)
        doc2_row = session.get(Document, uuid.UUID(doc2_id))
        assert doc2_row is not None
        read_storage.delete(doc2_row.storage_key)

    missing_stream = read_api.get(
        f"/api/v1/documents/{doc2_id}/file",
        headers={"X-Org-Id": str(org_a)},
    )
    assert missing_stream.status_code == 404
    assert str(read_storage.root_dir) not in missing_stream.text

    # Cross-organization isolation: Org B cannot see Org A's doc2
    _, org_b, _ = _register_and_login(
        read_api, email="docread_b@example.com", org_name="DocRead Org B"
    )
    assert (
        read_api.get(f"/api/v1/documents/{doc2_id}", headers={"X-Org-Id": str(org_b)}).status_code
        == 404
    )
    assert (
        read_api.get(
            f"/api/v1/documents/{doc2_id}/file", headers={"X-Org-Id": str(org_b)}
        ).status_code
        == 404
    )


def test_invoice_grounding_retrieval_and_tenant_isolation(
    read_api: TestClient,
    read_storage: LocalStorageBackend,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    _, org_a, csrf_a = _register_and_login(
        read_api, email="ground_a@example.com", org_name="Grounding Org A"
    )
    client_id = read_api.post(
        "/api/v1/clients",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={"name": "Grounding Client", "state_code": "29"},
    ).json()["id"]

    up = read_api.post(
        f"/api/v1/clients/{client_id}/documents",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        files={"file": ("inv.pdf", _SAMPLE_PDF, "application/pdf")},
    ).json()
    doc_id = uuid.UUID(up["document_id"])
    job_id = uuid.UUID(up["job_id"])

    grounding_id = uuid.uuid4()
    invoice_id = uuid.uuid4()
    artifact_key = f"orgs/{org_a}/grounding/{grounding_id}.json"
    artifact = DocumentGroundingResultData(
        document_id=doc_id,
        extraction_schema_version="1.0",
        preprocessing_schema_version="1.0",
        fields=[
            FieldGroundingResult(
                field_path="supplier.gstin",
                proposed_value="29AAACK1234F1Z5",
                status="grounded",
                matched_text="29AAACK1234F1Z5",
                page_index=0,
                bboxes=[BoundingBox(x0=0.1, y0=0.2, x1=0.4, y1=0.25)],
                ocr_confidence=0.97,
                match_method="exact",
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
    raw = artifact.model_dump_json().encode("utf-8")
    read_storage.save_bytes(raw, storage_key=artifact_key)
    sha = hashlib.sha256(raw).hexdigest()

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a)
        preproc_id = uuid.uuid4()
        extract_id = uuid.uuid4()
        valid_id = uuid.uuid4()
        conf_id = uuid.uuid4()

        session.add(
            DocumentPreprocessingResult(
                id=preproc_id,
                org_id=org_a,
                document_id=doc_id,
                schema_version="1.0",
                processing_path="text_layer",
                page_count=1,
                artifact_storage_key=f"orgs/{org_a}/preproc/{preproc_id}.json",
                artifact_sha256=sha,
                artifact_size_bytes=len(raw),
            )
        )
        session.add(
            DocumentExtractionResult(
                id=extract_id,
                org_id=org_a,
                document_id=doc_id,
                job_id=job_id,
                schema_version="1.0",
                provider_name="mock",
                model_name="mock",
                status="succeeded",
                attempt_number=1,
                raw_artifact_storage_key=f"orgs/{org_a}/extract/{extract_id}_raw.json",
                raw_artifact_sha256=sha,
                structured_artifact_storage_key=f"orgs/{org_a}/extract/{extract_id}.json",
                structured_artifact_sha256=sha,
            )
        )
        session.flush()
        session.add(
            DocumentGroundingResult(
                id=grounding_id,
                org_id=org_a,
                document_id=doc_id,
                extraction_result_id=extract_id,
                preprocessing_result_id=preproc_id,
                job_id=job_id,
                schema_version="1.0",
                extraction_schema_version="1.0",
                preprocessing_schema_version="1.0",
                status="succeeded",
                attempt_number=1,
                total_fields=1,
                grounded_count=1,
                ambiguous_count=0,
                ungrounded_count=0,
                missing_count=0,
                artifact_storage_key=artifact_key,
                artifact_sha256=sha,
            )
        )
        session.flush()
        # Insert minimal validation & confidence rows via raw SQL or ORM? Let's use ORM!
        from app.models.document import DocumentConfidenceResult, DocumentValidationResult

        session.add(
            DocumentValidationResult(
                id=valid_id,
                org_id=org_a,
                document_id=doc_id,
                extraction_result_id=extract_id,
                grounding_result_id=grounding_id,
                job_id=job_id,
                schema_version="1.0",
                extraction_schema_version="1.0",
                grounding_schema_version="1.0",
                overall_status="valid",
                attempt_number=1,
                total_checks=1,
                passed_count=1,
                failed_error_count=0,
                failed_warning_count=0,
                not_evaluated_count=0,
                artifact_storage_key=f"orgs/{org_a}/valid/{valid_id}.json",
                artifact_sha256=sha,
            )
        )
        session.flush()
        session.add(
            DocumentConfidenceResult(
                id=conf_id,
                org_id=org_a,
                document_id=doc_id,
                extraction_result_id=extract_id,
                grounding_result_id=grounding_id,
                validation_result_id=valid_id,
                job_id=job_id,
                schema_version="1.0",
                routing_policy_version="1.0",
                extraction_schema_version="1.0",
                grounding_schema_version="1.0",
                validation_schema_version="1.0",
                routing_outcome="auto_approval_eligible",
                attempt_number=1,
                evaluated_field_count=1,
                missing_field_count=0,
                auto_approval_eligible=True,
                artifact_storage_key=f"orgs/{org_a}/conf/{conf_id}.json",
                artifact_sha256=sha,
            )
        )
        session.flush()
        session.flush()
        session.add(
            Invoice(
                id=invoice_id,
                org_id=org_a,
                client_id=uuid.UUID(client_id),
                document_id=doc_id,
                extraction_result_id=extract_id,
                grounding_result_id=grounding_id,
                validation_result_id=valid_id,
                confidence_result_id=conf_id,
                status="needs_review",
                version=1,
                routing_outcome="auto_approval_eligible",
                validation_status="valid",
                has_manual_corrections=False,
            )
        )

    res = read_api.get(
        f"/api/v1/invoices/{invoice_id}/grounding",
        headers={"X-Org-Id": str(org_a)},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["invoice_id"] == str(invoice_id)
    assert body["fields"][0]["field_path"] == "supplier.gstin"
    assert body["fields"][0]["bboxes"][0]["x0"] == 0.1

    # Cross-org isolation
    _, org_b, _ = _register_and_login(
        read_api, email="ground_b@example.com", org_name="Grounding Org B"
    )
    assert (
        read_api.get(
            f"/api/v1/invoices/{invoice_id}/grounding",
            headers={"X-Org-Id": str(org_b)},
        ).status_code
        == 404
    )
