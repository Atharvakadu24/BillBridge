from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.config import DatabaseSettings
from app.db.session import session_scope
from app.db.tenant import set_tenant_context
from app.invoices.handler import InvoiceMaterializationHandler
from app.jobs.service import claim_next_job
from app.models import (
    Invoice,
    InvoiceCorrection,
    InvoiceDecision,
    Membership,
)
from app.storage.local import LocalStorageBackend
from app.worker.handler import PermanentJobError
from tests.conftest import build_alembic_config
from tests.test_invoice_review_integration import (
    _build_review_test_app,
    _proposal,
    _register_and_login,
    _seed_processed_invoice,
)

pytestmark = pytest.mark.integration


def test_invoice_approve_reject_lifecycle_eligibility_security_and_concurrency(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    app = _build_review_test_app(runtime_session_factory, storage)
    api_a = TestClient(app)
    api_b = TestClient(app)
    api_viewer = TestClient(app)
    api_anon = TestClient(app)

    user_a, org_a, _sess_a, csrf_a = _register_and_login(
        api_a, email="dec.a@example.com", org_name="Decision Org A"
    )
    _user_b, org_b, _sess_b, csrf_b = _register_and_login(
        api_b, email="dec.b@example.com", org_name="Decision Org B"
    )

    # Create a viewer user inside Org A.
    viewer_id, _, _, viewer_csrf = _register_and_login(
        api_viewer, email="viewer.a@example.com", org_name="Viewer Own Org"
    )
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a)
        session.add(Membership(user_id=viewer_id, org_id=org_a, role="viewer"))

    client_resp = api_a.post(
        "/api/v1/clients",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={"name": "Decision Client"},
    )
    assert client_resp.status_code == 201
    client_a = uuid.UUID(client_resp.json()["id"])

    # 1. Seed invalid invoice (grand_total mismatch -> blocking validation error).
    inv_id = _seed_processed_invoice(
        migration_engine,
        runtime_session_factory,
        storage,
        org_id=org_a,
        user_id=user_a,
        client_id=client_a,
        proposal=_proposal(grand_total="9999.00"),
    )

    # Unauthenticated -> 401; viewer -> 403; missing CSRF -> 403; cross-org -> 404.
    assert (
        api_anon.post(
            f"/api/v1/invoices/{inv_id}/approve",
            headers={"X-Org-Id": str(org_a)},
            json={"expected_version": 1},
        ).status_code
        == 401
    )
    assert (
        api_viewer.post(
            f"/api/v1/invoices/{inv_id}/approve",
            headers={"X-Org-Id": str(org_a), "X-CSRF-Token": viewer_csrf},
            json={"expected_version": 1},
        ).status_code
        == 403
    )
    assert (
        api_a.post(
            f"/api/v1/invoices/{inv_id}/approve",
            headers={"X-Org-Id": str(org_a)},
            json={"expected_version": 1},
        ).status_code
        == 403
    )
    assert (
        api_b.post(
            f"/api/v1/invoices/{inv_id}/approve",
            headers={"X-Org-Id": str(org_b), "X-CSRF-Token": csrf_b},
            json={"expected_version": 1},
        ).status_code
        == 404
    )

    # Blocking validation error -> 422.
    bad_approve = api_a.post(
        f"/api/v1/invoices/{inv_id}/approve",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={"expected_version": 1},
    )
    assert bad_approve.status_code == 422

    # Fix grand_total via PATCH -> version=2, revalidated_version=2, valid.
    patch_resp = api_a.patch(
        f"/api/v1/invoices/{inv_id}",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={"expected_version": 1, "grand_total": "1180.00"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["version"] == 2

    # Simulate stale revalidation (revalidated_version != version) -> 422.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a)
        inv_row = session.get(Invoice, inv_id)
        assert inv_row is not None
        inv_row.revalidated_version = 1
    assert (
        api_a.post(
            f"/api/v1/invoices/{inv_id}/approve",
            headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
            json={"expected_version": 2},
        ).status_code
        == 422
    )
    # Restore current-version revalidation.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a)
        inv_row = session.get(Invoice, inv_id)
        assert inv_row is not None
        inv_row.revalidated_version = 2

    # Stale expected_version -> 409.
    assert (
        api_a.post(
            f"/api/v1/invoices/{inv_id}/approve",
            headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
            json={"expected_version": 1},
        ).status_code
        == 409
    )

    # Approve at version=2 -> status=approved, version=3, decision_history recorded.
    approve_resp = api_a.post(
        f"/api/v1/invoices/{inv_id}/approve",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={"expected_version": 2},
    )
    assert approve_resp.status_code == 200
    approved = approve_resp.json()
    assert approved["status"] == "approved"
    assert approved["version"] == 3
    assert approved["approved_by"] == str(user_a)
    assert approved["approved_at"] is not None
    assert len(approved["decision_history"]) == 1
    assert approved["decision_history"][0]["decision"] == "approved"
    assert approved["decision_history"][0]["decided_by"] == str(user_a)
    assert approved["decision_history"][0]["previous_version"] == 2
    assert approved["decision_history"][0]["new_version"] == 3

    # Finalized (approved) invoice cannot be approved again, rejected, or edited -> 409.
    assert (
        api_a.post(
            f"/api/v1/invoices/{inv_id}/approve",
            headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
            json={"expected_version": 3},
        ).status_code
        == 409
    )
    assert (
        api_a.post(
            f"/api/v1/invoices/{inv_id}/reject",
            headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
            json={"expected_version": 3, "reason": "Late rejection"},
        ).status_code
        == 409
    )
    assert (
        api_a.patch(
            f"/api/v1/invoices/{inv_id}",
            headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
            json={"expected_version": 3, "supplier_name": "Should Fail"},
        ).status_code
        == 409
    )

    # 2. Seed a second valid invoice to test concurrent approve vs reject & rejection behavior.
    inv2_id = _seed_processed_invoice(
        migration_engine,
        runtime_session_factory,
        storage,
        org_id=org_a,
        user_id=user_a,
        client_id=client_a,
        proposal=_proposal(grand_total="1180.00"),
    )

    # Invalid/blank rejection reason -> 422.
    assert (
        api_a.post(
            f"/api/v1/invoices/{inv2_id}/reject",
            headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
            json={"expected_version": 1, "reason": "   "},
        ).status_code
        == 422
    )

    # Concurrent approve vs reject on expected_version=1 -> exactly [200, 409].
    def _do_approve() -> int:
        return api_a.post(
            f"/api/v1/invoices/{inv2_id}/approve",
            headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
            json={"expected_version": 1},
        ).status_code

    def _do_reject() -> int:
        return api_a.post(
            f"/api/v1/invoices/{inv2_id}/reject",
            headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
            json={"expected_version": 1, "reason": "Incorrect GSTIN"},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_do_approve)
        f2 = pool.submit(_do_reject)
        race_statuses = sorted([f1.result(), f2.result()])
    assert race_statuses == [200, 409]

    # 3. Seed a third invoice for explicit rejection & worker-overwrite guard.
    inv3_id = _seed_processed_invoice(
        migration_engine,
        runtime_session_factory,
        storage,
        org_id=org_a,
        user_id=user_a,
        client_id=client_a,
        proposal=_proposal(grand_total="1180.00"),
    )
    rej_resp = api_a.post(
        f"/api/v1/invoices/{inv3_id}/reject",
        headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
        json={"expected_version": 1, "reason": "Duplicate invoice upload"},
    )
    assert rej_resp.status_code == 200
    rej_json = rej_resp.json()
    assert rej_json["status"] == "rejected"
    assert rej_json["version"] == 2
    assert rej_json["rejected_by"] == str(user_a)
    assert rej_json["rejection_reason"] == "Duplicate invoice upload"
    assert rej_json["decision_history"][0]["decision"] == "rejected"
    assert rej_json["decision_history"][0]["reason"] == "Duplicate invoice upload"

    # Worker retry cannot overwrite a rejected invoice.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a)
        inv3 = session.get(Invoice, inv3_id)
        assert inv3 is not None
        doc3_id = inv3.document_id
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'invoice')"
            ),
            {"id": uuid.uuid4(), "org_id": org_a, "doc_id": doc3_id},
        )
    claim = claim_next_job(runtime_session_factory, worker_id="rej-worker-guard")
    assert claim is not None
    mat_handler = InvoiceMaterializationHandler(runtime_session_factory, storage=storage)
    with pytest.raises(PermanentJobError, match="finalized invoice"):
        mat_handler.handle(claim)

    # Insufficient data check: seed invoice missing invoice_number -> 422 on approve.
    inv4_id = _seed_processed_invoice(
        migration_engine,
        runtime_session_factory,
        storage,
        org_id=org_a,
        user_id=user_a,
        client_id=client_a,
        proposal=_proposal(grand_total="1180.00"),
    )
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a)
        inv4 = session.get(Invoice, inv4_id)
        assert inv4 is not None
        inv4.invoice_number = None
    assert (
        api_a.post(
            f"/api/v1/invoices/{inv4_id}/approve",
            headers={"X-Org-Id": str(org_a), "X-CSRF-Token": csrf_a},
            json={"expected_version": 1},
        ).status_code
        == 422
    )

    # Verify original correction history & audit rows are preserved.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a)
        assert session.query(InvoiceCorrection).filter_by(invoice_id=inv_id).count() == 1
        assert session.query(InvoiceDecision).filter_by(invoice_id=inv_id).count() == 1

    app.dependency_overrides.clear()


def test_invoice_decisions_rls_append_only_privileges_and_migration_0018(
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    db_settings: DatabaseSettings,
) -> None:
    with session_scope(runtime_session_factory) as session:
        assert session.query(InvoiceDecision).all() == []

    with pytest.raises(ProgrammingError):
        with session_scope(runtime_session_factory) as session:
            set_tenant_context(session, uuid.uuid4())
            session.execute(text("DELETE FROM invoice_decisions"))

    with migration_engine.connect() as conn:
        privs = (
            conn.execute(
                text(
                    "SELECT privilege_type "
                    "FROM information_schema.role_table_grants "
                    "WHERE grantee = 'billbridge_app' AND table_name = 'invoice_decisions'"
                )
            )
            .scalars()
            .all()
        )
        assert set(privs) == {"SELECT", "INSERT"}

    alembic_cfg = build_alembic_config(db_settings)
    command.downgrade(alembic_cfg, "0017_invoice_corrections")
    with migration_engine.connect() as conn:
        assert (
            conn.execute(text("SELECT to_regclass('public.invoice_decisions')")).scalar_one()
            is None
        )

    command.upgrade(alembic_cfg, "head")
    with migration_engine.connect() as conn:
        assert (
            conn.execute(text("SELECT to_regclass('public.invoice_decisions')")).scalar_one()
            == "invoice_decisions"
        )
