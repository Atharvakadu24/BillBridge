from __future__ import annotations

import datetime as dt
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.auth.dependencies import get_auth_settings, get_session_factory
from app.auth.router import router as auth_router
from app.clients.router import router as clients_router
from app.confidence.handler import ConfidenceHandler
from app.config import AuthSettings, DatabaseSettings, PreprocessingSettings, WorkerSettings
from app.db.session import session_scope
from app.db.tenant import set_tenant_context
from app.extraction.fake import FakeExtractionProvider
from app.extraction.handler import ExtractionHandler
from app.extraction.schemas import (
    ExtractedInvoiceProposal,
    InvoiceHeader,
    InvoiceLineItem,
    InvoiceTotals,
)
from app.grounding.handler import GroundingHandler
from app.invoices.handler import InvoiceMaterializationHandler
from app.invoices.router import router as invoices_router
from app.models import (
    DocumentConfidenceResult,
    DocumentExtractionResult,
    DocumentGroundingResult,
    DocumentValidationResult,
    Invoice,
    InvoiceCorrection,
)
from app.organizations.router import router as organizations_router
from app.preprocessing.handler import PreprocessingHandler
from app.preprocessing.ocr import OcrWord
from app.preprocessing.schemas import BoundingBox
from app.storage.local import LocalStorageBackend
from app.validation.gstin import compute_gstin_checksum
from app.validation.handler import ValidationHandler
from app.worker.runner import DocumentWorker
from tests.conftest import build_alembic_config
from tests.test_preprocessing_unit import build_minimal_pdf

pytestmark = pytest.mark.integration


class _DeterministicOcrStub:
    def recognize(self, image: Image.Image, *, timeout_seconds: float) -> list[OcrWord]:
        return [
            OcrWord(
                text="SCANNED",
                bbox=BoundingBox(x0=0.1, y0=0.1, x1=0.3, y1=0.2),
                confidence=0.95,
                line_key=(1, 1, 1),
            )
        ]


def _build_review_test_app(
    runtime_session_factory: sessionmaker[Session],
    storage: LocalStorageBackend,
) -> FastAPI:
    test_app = FastAPI()
    test_app.state.storage_backend = storage
    test_app.include_router(auth_router)
    test_app.include_router(organizations_router)
    test_app.include_router(clients_router)
    test_app.include_router(invoices_router)
    test_app.dependency_overrides[get_session_factory] = lambda: runtime_session_factory
    test_app.dependency_overrides[get_auth_settings] = lambda: AuthSettings(
        environment="development",
        cookie_secure=False,
        session_ttl_seconds=3600,
    )
    return test_app


def _register_and_login(
    api: TestClient,
    *,
    email: str,
    org_name: str,
) -> tuple[uuid.UUID, uuid.UUID, str, str]:
    reg = api.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "StrongPassword!123",
            "organization_name": org_name,
        },
    )
    assert reg.status_code == 201
    user_id = uuid.UUID(reg.json()["user_id"])
    org_id = uuid.UUID(reg.json()["organization_id"])

    login = api.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword!123"},
    )
    assert login.status_code == 200
    return (
        user_id,
        org_id,
        login.cookies["billbridge_session"],
        login.cookies["billbridge_csrf"],
    )


def _seed_processed_invoice(
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    storage: LocalStorageBackend,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    client_id: uuid.UUID,
    proposal: ExtractedInvoiceProposal,
) -> uuid.UUID:
    gstin = f"29ABCDE1234F1Z{compute_gstin_checksum('29ABCDE1234F1Z')}"
    pdf_bytes = build_minimal_pdf(
        [
            f"Synthetic Seller {gstin} INV-2027-001 2027-01-01 "
            "Cloud Accounting 1 1000.00 18 90.00 1180.00 INR"
        ]
    )
    doc_id = uuid.uuid4()
    job_id = uuid.uuid4()
    storage_key = f"orgs/{org_id}/clients/{client_id}/{doc_id.hex}.pdf"
    storage.save_bytes(pdf_bytes, storage_key=storage_key)

    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO documents "
                "(id, org_id, client_id, uploaded_by, storage_key, original_name, "
                "mime_type, size_bytes, sha256) "
                "VALUES (:id, :org_id, :client_id, :uploaded_by, :storage_key, :orig, "
                ":mime, :size, :sha)"
            ),
            {
                "id": doc_id,
                "org_id": org_id,
                "client_id": client_id,
                "uploaded_by": user_id,
                "storage_key": storage_key,
                "orig": "synthetic.pdf",
                "mime": "application/pdf",
                "size": len(pdf_bytes),
                "sha": doc_id.hex * 2,
            },
        )
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'queued')"
            ),
            {"id": job_id, "org_id": org_id, "doc_id": doc_id},
        )

    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="review-test-worker"),
        stage_handlers={
            "queued": PreprocessingHandler(
                runtime_session_factory,
                storage=storage,
                settings=PreprocessingSettings(),
                ocr_engine=_DeterministicOcrStub(),
            ),
            "extraction": ExtractionHandler(
                runtime_session_factory,
                storage=storage,
                provider=FakeExtractionProvider(proposal=proposal, model_name="fake-v1"),
            ),
            "grounding": GroundingHandler(runtime_session_factory, storage=storage),
            "validation": ValidationHandler(runtime_session_factory, storage=storage),
            "confidence": ConfidenceHandler(runtime_session_factory, storage=storage),
            "invoice": InvoiceMaterializationHandler(runtime_session_factory, storage=storage),
        },
    )
    for _ in range(6):
        assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        inv = session.query(Invoice).filter_by(document_id=doc_id).one()
        return inv.id


def _proposal(*, grand_total: str = "1180.00") -> ExtractedInvoiceProposal:
    gstin = f"29ABCDE1234F1Z{compute_gstin_checksum('29ABCDE1234F1Z')}"
    return ExtractedInvoiceProposal(
        header=InvoiceHeader(
            supplier_name="Synthetic Seller",
            supplier_gstin=gstin,
            invoice_number="INV-2027-001",
            invoice_date=dt.date(2027, 1, 1),
        ),
        line_items=[
            InvoiceLineItem(
                description="Cloud Accounting",
                quantity=Decimal("1"),
                rate=Decimal("1000.00"),
                taxable_value=Decimal("1000.00"),
                tax_rate=Decimal("18"),
                cgst_amount=Decimal("90.00"),
                sgst_amount=Decimal("90.00"),
            )
        ],
        totals=InvoiceTotals(
            taxable_total=Decimal("1000.00"),
            cgst_total=Decimal("90.00"),
            sgst_total=Decimal("90.00"),
            grand_total=Decimal(grand_total),
            currency="INR",
        ),
    )


def test_invoice_listing_detail_correction_audit_revalidation_and_conflicts(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    app = _build_review_test_app(runtime_session_factory, storage)
    api_a = TestClient(app)
    api_b = TestClient(app)
    api_anon = TestClient(app)

    user_a, org_a, _sess_a, csrf_a = _register_and_login(
        api_a, email="acc.a@example.com", org_name="Review Org A"
    )
    _user_b, org_b, _sess_b, csrf_b = _register_and_login(
        api_b, email="acc.b@example.com", org_name="Review Org B"
    )

    client_resp = api_a.post(
        "/api/v1/clients",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={"name": "Client Alpha"},
    )
    assert client_resp.status_code == 201
    client_a = uuid.UUID(client_resp.json()["id"])

    # Seed an invalid invoice (grand_total mismatch: 9999.00 vs 1180.00).
    inv_id = _seed_processed_invoice(
        migration_engine,
        runtime_session_factory,
        storage,
        org_id=org_a,
        user_id=user_a,
        client_id=client_a,
        proposal=_proposal(grand_total="9999.00"),
    )

    # Unauthenticated access -> 401.
    assert api_anon.get("/api/v1/invoices", headers={"X-Org-Id": str(org_a)}).status_code == 401

    # List & filter invoices in Org A.
    listed = api_a.get(
        "/api/v1/invoices",
        params={"client_id": str(client_a), "status": "high_risk_review"},
        headers={"X-Org-Id": str(org_a)},
    )
    assert listed.status_code == 200
    assert len(listed.json()["invoices"]) == 1
    assert listed.json()["invoices"][0]["id"] == str(inv_id)

    # Detail retrieval returns lines and pipeline IDs without internal storage keys.
    detail = api_a.get(
        f"/api/v1/invoices/{inv_id}",
        headers={"X-Org-Id": str(org_a)},
    )
    assert detail.status_code == 200
    detail_json = detail.json()
    assert detail_json["version"] == 1
    assert detail_json["validation_status"] == "invalid"
    assert len(detail_json["lines"]) == 1
    assert "storage_key" not in detail.text

    # Cross-tenant Org B cannot read or patch Org A's invoice.
    assert (
        api_b.get(
            f"/api/v1/invoices/{inv_id}",
            headers={"X-Org-Id": str(org_b)},
        ).status_code
        == 404
    )
    assert (
        api_b.patch(
            f"/api/v1/invoices/{inv_id}",
            headers={"X-Org-Id": str(org_b), "X-CSRF-Token": csrf_b},
            json={"expected_version": 1, "grand_total": "1180.00"},
        ).status_code
        == 404
    )

    # Missing CSRF -> 403.
    assert (
        api_a.patch(
            f"/api/v1/invoices/{inv_id}",
            headers={"X-Org-Id": str(org_a)},
            json={"expected_version": 1, "grand_total": "1180.00"},
        ).status_code
        == 403
    )

    # Correct grand_total and update line item -> increments version, records audit, revalidates.
    patch_resp = api_a.patch(
        f"/api/v1/invoices/{inv_id}",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={
            "expected_version": 1,
            "grand_total": "1180.00",
            "line_items": [
                {
                    "description": "Cloud Accounting (Corrected)",
                    "quantity": "1",
                    "rate": "1000.00",
                    "taxable_value": "1000.00",
                    "tax_rate": "18",
                    "cgst_amount": "90.00",
                    "sgst_amount": "90.00",
                }
            ],
        },
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.json()
    assert patched["version"] == 2
    assert patched["grand_total_paise"] == 118000
    assert patched["has_manual_corrections"] is True
    assert patched["validation_status"] == "valid"
    assert patched["routing_outcome"] == "manual_review_required"  # never auto_approval_eligible
    assert patched["status"] == "needs_review"
    assert patched["revalidated_version"] == 2
    assert len(patched["correction_history"]) == 1
    audit = patched["correction_history"][0]
    assert audit["corrected_by"] == str(user_a)
    assert audit["previous_version"] == 1
    assert audit["new_version"] == 2
    assert audit["revalidation_status"] == "valid"
    assert audit["field_changes"][0]["field_path"] == "totals.grand_total"
    assert audit["field_changes"][0]["previous_value"] == 999900
    assert audit["field_changes"][0]["new_value"] == 118000
    assert audit["line_changes"][0]["action"] == "updated"

    # Manually edited grand_total has NO fabricated grounding evidence in revalidation findings.
    grand_finding = next(
        f
        for f in patched["latest_revalidation_findings"]
        if f["rule_code"] == "INV_GRAND_TOTAL_RECONCILE"
    )
    gt_ref = next(
        r for r in grand_finding["evidence_refs"] if r["field_path"] == "totals.grand_total"
    )
    assert gt_ref["grounding_status"] == "ungrounded"
    assert gt_ref["bboxes"] == []

    # Second sequential correction (v2 -> v3): edit only supplier_name.
    # Prior edited totals.grand_total stays ungrounded; untouched supplier_gstin stays grounded.
    patch_v3 = api_a.patch(
        f"/api/v1/invoices/{inv_id}",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={"expected_version": 2, "supplier_name": "Updated Synthetic Seller"},
    )
    assert patch_v3.status_code == 200
    patched_v3 = patch_v3.json()
    assert patched_v3["version"] == 3
    grand_finding_v3 = next(
        f
        for f in patched_v3["latest_revalidation_findings"]
        if f["rule_code"] == "INV_GRAND_TOTAL_RECONCILE"
    )
    gt_ref_v3 = next(
        r for r in grand_finding_v3["evidence_refs"] if r["field_path"] == "totals.grand_total"
    )
    assert gt_ref_v3["grounding_status"] == "ungrounded"
    assert gt_ref_v3["bboxes"] == []

    gstin_finding_v3 = next(
        f
        for f in patched_v3["latest_revalidation_findings"]
        if f["rule_code"] == "GSTIN_SUPPLIER_CHECKSUM"
    )
    assert gstin_finding_v3["evidence_refs"][0]["grounding_status"] == "grounded"

    # Concurrent correction race on expected_version=3: exactly 1 succeeds, 1 gets 409 Conflict.
    def _concurrent_patch(name: str) -> int:
        resp = api_a.patch(
            f"/api/v1/invoices/{inv_id}",
            headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
            json={"expected_version": 3, "place_of_supply": name},
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(_concurrent_patch, ["29-Karnataka", "27-Maharashtra"]))
    assert statuses == [200, 409]

    # billbridge_app cannot UPDATE or DELETE invoice_corrections (append-only enforcement).
    with pytest.raises(ProgrammingError):
        with session_scope(runtime_session_factory) as session:
            set_tenant_context(session, org_a)
            session.execute(text("DELETE FROM invoice_corrections"))

    # Stale expected_version -> 409 Conflict without mutating version or audit history.
    conflict_resp = api_a.patch(
        f"/api/v1/invoices/{inv_id}",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={"expected_version": 1, "supplier_name": "Stale Overwrite"},
    )
    assert conflict_resp.status_code == 409

    # Original extraction/grounding/validation/confidence DB rows & artifacts remain untouched.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a)
        extract_row = session.query(DocumentExtractionResult).one()
        ground_row = session.query(DocumentGroundingResult).one()
        valid_row = session.query(DocumentValidationResult).one()
        conf_row = session.query(DocumentConfidenceResult).one()
        assert valid_row.overall_status == "invalid"
        assert conf_row.routing_outcome == "incomplete_or_high_risk"
        with storage.open_read(extract_row.structured_artifact_storage_key) as f:
            orig_prop = ExtractedInvoiceProposal.model_validate_json(f.read())
            assert orig_prop.totals.grand_total == Decimal("9999.00")
        assert storage.exists(ground_row.artifact_storage_key)

    app.dependency_overrides.clear()


def test_invoice_corrections_rls_append_only_privileges_and_migration_0017(
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    db_settings: DatabaseSettings,
) -> None:
    with session_scope(runtime_session_factory) as session:
        assert session.query(InvoiceCorrection).all() == []

    with migration_engine.connect() as conn:
        privs = (
            conn.execute(
                text(
                    "SELECT privilege_type "
                    "FROM information_schema.role_table_grants "
                    "WHERE grantee = 'billbridge_app' AND table_name = 'invoice_corrections'"
                )
            )
            .scalars()
            .all()
        )
        assert set(privs) == {"SELECT", "INSERT"}

    alembic_cfg = build_alembic_config(db_settings)
    command.downgrade(alembic_cfg, "0016_canonical_invoices")
    with migration_engine.connect() as conn:
        assert (
            conn.execute(text("SELECT to_regclass('public.invoice_corrections')")).scalar_one()
            is None
        )

    command.upgrade(alembic_cfg, "head")
    with migration_engine.connect() as conn:
        assert (
            conn.execute(text("SELECT to_regclass('public.invoice_corrections')")).scalar_one()
            == "invoice_corrections"
        )
