from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.auth.dependencies import get_auth_settings, get_session_factory
from app.auth.router import router as auth_router
from app.clients.router import router as clients_router
from app.confidence.handler import ConfidenceHandler
from app.config import AuthSettings, PreprocessingSettings, WorkerSettings
from app.documents.router import documents_read_router, get_storage_backend
from app.documents.router import router as documents_router
from app.extraction.handler import ExtractionHandler
from app.extraction.provider import (
    ExtractionProviderResponse,
    ExtractionRequest,
    PermanentExtractionError,
)
from app.extraction.schemas import (
    ExtractedInvoiceProposal,
    InvoiceHeader,
    InvoiceLineItem,
    InvoiceTotals,
)
from app.grounding.handler import GroundingHandler
from app.invoices.handler import InvoiceMaterializationHandler
from app.invoices.router import router as invoices_router
from app.organizations.router import router as organizations_router
from app.preprocessing.handler import PreprocessingHandler
from app.storage.local import LocalStorageBackend
from app.validation.gstin import compute_gstin_checksum
from app.validation.handler import ValidationHandler
from app.worker.runner import DocumentWorker

pytestmark = pytest.mark.integration

_SUPPLIER_GSTIN = f"29AAACK1234F1Z{compute_gstin_checksum('29AAACK1234F1Z')}"
_BUYER_GSTIN = f"29AAACM1122K1Z{compute_gstin_checksum('29AAACM1122K1Z')}"


def _build_digital_pdf(lines: list[str]) -> bytes:
    """Build a minimal valid 1-page PDF with an extractable Helvetica text layer."""
    text_ops = ["BT", "/F1 12 Tf", "72 740 Td"]
    for idx, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx > 0:
            text_ops.append("0 -20 Td")
        text_ops.append(f"({escaped}) Tj")
    text_ops.append("ET")
    stream_bytes = "\n".join(text_ops).encode("latin-1")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
        ),
        (
            f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    trailer = f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
    buf.extend(trailer.encode("latin-1"))
    return bytes(buf)


class _DeterministicMismatchProvider:
    """Fake ExtractionProvider proposing an invoice with an intentional grand_total mismatch."""

    def extract(self, request: ExtractionRequest) -> ExtractionProviderResponse:
        proposal = ExtractedInvoiceProposal(
            header=InvoiceHeader(
                supplier_name="Kaveri Office Supplies",
                supplier_gstin=_SUPPLIER_GSTIN,
                buyer_name="Meridian Retail Pvt Ltd",
                buyer_gstin=_BUYER_GSTIN,
                invoice_number="INV-2027-0842",
                invoice_date=date(2027, 1, 1),
                place_of_supply="29-Karnataka",
            ),
            line_items=[
                InvoiceLineItem(
                    description="A4 Copier Paper",
                    hsn_sac_code="4802",
                    quantity=Decimal("50"),
                    unit="Ream",
                    rate=Decimal("770.00"),
                    taxable_value=Decimal("38500.00"),
                    tax_rate=Decimal("18"),
                    cgst_amount=Decimal("3465.00"),
                    sgst_amount=Decimal("3465.00"),
                    igst_amount=Decimal("0.00"),
                    cess_amount=Decimal("0.00"),
                )
            ],
            totals=InvoiceTotals(
                taxable_total=Decimal("38500.00"),
                cgst_total=Decimal("3465.00"),
                sgst_total=Decimal("3465.00"),
                igst_total=Decimal("0.00"),
                cess_total=Decimal("0.00"),
                round_off=Decimal("0.00"),
                grand_total=Decimal("45548.00"),
                currency="INR",
            ),
        )
        return ExtractionProviderResponse(
            provider_name="fake-deterministic",
            model_name="fake-1.0",
            raw_response_text=proposal.model_dump_json(),
            proposal=proposal,
        )


class _PermanentFailProvider:
    def extract(self, request: ExtractionRequest) -> ExtractionProviderResponse:
        raise PermanentExtractionError(
            "Simulated permanent extraction failure at C:\\secret\\x.json"
        )


def _build_worker(
    session_factory: sessionmaker[Session],
    storage: LocalStorageBackend,
    provider: object,
) -> DocumentWorker:
    worker_settings = WorkerSettings(
        worker_id=f"e2e-worker-{uuid.uuid4().hex[:6]}",
        poll_interval_seconds=0.1,
        lease_timeout_seconds=120,
    )
    preproc = PreprocessingHandler(
        session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    extract = ExtractionHandler(
        session_factory,
        storage=storage,
        provider=provider,  # type: ignore[arg-type]
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    ground = GroundingHandler(
        session_factory,
        storage=storage,
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    valid = ValidationHandler(
        session_factory,
        storage=storage,
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    conf = ConfidenceHandler(
        session_factory,
        storage=storage,
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    inv = InvoiceMaterializationHandler(
        session_factory,
        storage=storage,
        lease_timeout_seconds=worker_settings.lease_timeout_seconds,
    )
    return DocumentWorker(
        session_factory,
        settings=worker_settings,
        stage_handlers={
            "queued": preproc,
            "preprocessing": preproc,
            "extraction": extract,
            "grounding": ground,
            "validation": valid,
            "confidence": conf,
            "invoice": inv,
        },
    )


@pytest.fixture()
def e2e_storage(tmp_path: Path) -> LocalStorageBackend:
    return LocalStorageBackend(root_dir=tmp_path, max_size_bytes=2 * 1024 * 1024)


@pytest.fixture()
def e2e_api(
    runtime_session_factory: sessionmaker[Session],
    migration_engine: Engine,
    e2e_storage: LocalStorageBackend,
) -> Iterator[TestClient]:
    test_app = FastAPI()
    test_app.include_router(auth_router)
    test_app.include_router(organizations_router)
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
    test_app.dependency_overrides[get_storage_backend] = lambda: e2e_storage

    with TestClient(test_app) as client:
        yield client

    with migration_engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE sessions CASCADE"))


def _register_and_login(client: TestClient, *, prefix: str) -> tuple[uuid.UUID, str]:
    suffix = uuid.uuid4().hex[:8]
    email = f"{prefix}+{suffix}@example.com"
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "StrongPassword123!",
            "organization_name": f"{prefix} Org {suffix}",
            "full_name": "E2E Accountant",
        },
    )
    assert reg.status_code == 201
    org_id = uuid.UUID(reg.json()["organization_id"])
    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword123!"},
    )
    assert login.status_code == 200
    csrf = client.cookies.get("billbridge_csrf")
    assert csrf is not None
    return org_id, csrf


def test_full_end_to_end_invoice_lifecycle(
    e2e_api: TestClient,
    e2e_storage: LocalStorageBackend,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    # 1-2. Register & login
    org_id, csrf = _register_and_login(e2e_api, prefix="e2e")
    headers = {"X-Org-Id": str(org_id), "X-CSRF-Token": csrf}

    # 3. Create client
    cli_res = e2e_api.post(
        "/api/v1/clients",
        headers=headers,
        json={
            "name": "Meridian Retail Pvt Ltd",
            "gstin": _BUYER_GSTIN,
            "state_code": "29",
        },
    )
    assert cli_res.status_code == 201
    client_id = cli_res.json()["id"]

    # 4-5. Upload synthetic digital PDF with Idempotency-Key
    pdf_bytes = _build_digital_pdf(
        [
            "TAX INVOICE",
            "Kaveri Office Supplies",
            f"GSTIN {_SUPPLIER_GSTIN}",
            "INV-2027-0842",
            "2027-01-01",
            "Taxable 38500.00 CGST 3465.00 SGST 3465.00",
            "Grand Total 45430.00",
        ]
    )
    idem_key = f"e2e-{uuid.uuid4()}"
    up_res = e2e_api.post(
        f"/api/v1/clients/{client_id}/documents",
        headers={**headers, "Idempotency-Key": idem_key},
        files={"file": ("kaveri_inv.pdf", pdf_bytes, "application/pdf")},
    )
    assert up_res.status_code == 201
    doc_id = up_res.json()["document_id"]
    assert up_res.json()["job_status"] == "queued"

    # Idempotent replay returns 200 with same document_id
    replay_res = e2e_api.post(
        f"/api/v1/clients/{client_id}/documents",
        headers={**headers, "Idempotency-Key": idem_key},
        files={"file": ("kaveri_inv.pdf", pdf_bytes, "application/pdf")},
    )
    assert replay_res.status_code == 200
    assert replay_res.json()["document_id"] == doc_id
    assert replay_res.json()["idempotent_replay"] is True

    # 6-11. Execute full worker pipeline through real stage handlers
    worker = _build_worker(runtime_session_factory, e2e_storage, _DeterministicMismatchProvider())
    for _ in range(10):
        did_work = worker.run_once()
        if not did_work:
            break

    # 12. Retrieve document, file, invoice, and grounding evidence via real APIs
    doc_detail = e2e_api.get(f"/api/v1/documents/{doc_id}", headers=headers)
    assert doc_detail.status_code == 200
    assert doc_detail.json()["job_status"] == "succeeded"
    invoice_id = doc_detail.json()["invoice_id"]
    assert invoice_id is not None

    file_res = e2e_api.get(f"/api/v1/documents/{doc_id}/file", headers=headers)
    assert file_res.status_code == 200
    assert file_res.content == pdf_bytes
    assert file_res.headers["x-content-type-options"] == "nosniff"

    inv_res = e2e_api.get(f"/api/v1/invoices/{invoice_id}", headers=headers)
    assert inv_res.status_code == 200
    inv_body = inv_res.json()
    assert inv_body["version"] == 1
    assert inv_body["validation_status"] == "invalid"
    assert inv_body["grand_total_paise"] == 4554800

    ground_res = e2e_api.get(f"/api/v1/invoices/{invoice_id}/grounding", headers=headers)
    assert ground_res.status_code == 200
    ground_fields = {f["field_path"]: f for f in ground_res.json()["fields"]}
    assert ground_fields["header.supplier_gstin"]["status"] == "grounded"
    assert len(ground_fields["header.supplier_gstin"]["bboxes"]) >= 1

    # Approval blocked while invalid (422)
    blocked_approve = e2e_api.post(
        f"/api/v1/invoices/{invoice_id}/approve",
        headers=headers,
        json={"expected_version": 1},
    )
    assert blocked_approve.status_code == 422

    # 13-14. Correct grand_total -> revalidates to valid, version=2
    patch_res = e2e_api.patch(
        f"/api/v1/invoices/{invoice_id}",
        headers=headers,
        json={"expected_version": 1, "grand_total": "45430.00"},
    )
    assert patch_res.status_code == 200
    patched = patch_res.json()
    assert patched["version"] == 2
    assert patched["grand_total_paise"] == 4543000
    assert patched["has_manual_corrections"] is True
    assert patched["revalidated_version"] == 2
    assert patched["validation_status"] == "valid"
    assert len(patched["correction_history"]) == 1

    # Stale expected_version -> 409
    stale_patch = e2e_api.patch(
        f"/api/v1/invoices/{invoice_id}",
        headers=headers,
        json={"expected_version": 1, "supplier_name": "Should Fail"},
    )
    assert stale_patch.status_code == 409

    # 15-16. Approve invoice -> version=3, status=approved, decision_history recorded
    approve_res = e2e_api.post(
        f"/api/v1/invoices/{invoice_id}/approve",
        headers=headers,
        json={"expected_version": 2},
    )
    assert approve_res.status_code == 200
    approved = approve_res.json()
    assert approved["status"] == "approved"
    assert approved["version"] == 3
    assert len(approved["decision_history"]) == 1
    assert approved["decision_history"][0]["decision"] == "approved"

    # Finalized invoice resists further edits
    post_finalize_patch = e2e_api.patch(
        f"/api/v1/invoices/{invoice_id}",
        headers=headers,
        json={"expected_version": 3, "supplier_name": "Blocked"},
    )
    assert post_finalize_patch.status_code == 409

    # Cross-organization isolation -> 404 on document, file, invoice, grounding
    org_b, csrf_b = _register_and_login(e2e_api, prefix="other")
    headers_b = {"X-Org-Id": str(org_b), "X-CSRF-Token": csrf_b}
    assert e2e_api.get(f"/api/v1/documents/{doc_id}", headers=headers_b).status_code == 404
    assert e2e_api.get(f"/api/v1/documents/{doc_id}/file", headers=headers_b).status_code == 404
    assert e2e_api.get(f"/api/v1/invoices/{invoice_id}", headers=headers_b).status_code == 404
    assert (
        e2e_api.get(f"/api/v1/invoices/{invoice_id}/grounding", headers=headers_b).status_code
        == 404
    )


def test_permanent_extraction_failure_leaves_zero_materialized_invoices(
    e2e_api: TestClient,
    e2e_storage: LocalStorageBackend,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    org_id, csrf = _register_and_login(e2e_api, prefix="e2e-fail")
    headers = {"X-Org-Id": str(org_id), "X-CSRF-Token": csrf}

    client_id = e2e_api.post(
        "/api/v1/clients",
        headers=headers,
        json={"name": "Fail Client", "state_code": "29"},
    ).json()["id"]

    pdf_bytes = _build_digital_pdf(["TAX INVOICE", "Sample Text"])
    doc_id = e2e_api.post(
        f"/api/v1/clients/{client_id}/documents",
        headers=headers,
        files={"file": ("fail.pdf", pdf_bytes, "application/pdf")},
    ).json()["document_id"]

    worker = _build_worker(runtime_session_factory, e2e_storage, _PermanentFailProvider())
    for _ in range(5):
        if not worker.run_once():
            break

    doc_res = e2e_api.get(f"/api/v1/documents/{doc_id}", headers=headers)
    assert doc_res.status_code == 200
    body = doc_res.json()
    assert body["job_status"] == "dead"
    assert body["invoice_id"] is None
    assert body["last_error"] is not None
    assert "C:\\secret" not in body["last_error"]

    inv_list = e2e_api.get("/api/v1/invoices", headers=headers)
    assert inv_list.status_code == 200
    assert inv_list.json()["invoices"] == []
