from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.auth.dependencies import get_auth_settings, get_session_factory
from app.auth.router import router as auth_router
from app.clients.router import router as clients_router
from app.config import AuthSettings, DatabaseSettings
from app.db.session import session_scope
from app.db.tenant import get_tenant_context
from app.documents.router import get_storage_backend
from app.documents.router import router as documents_router
from app.models import Document, ExtractionJob, OutboxEvent, UploadIdempotencyKey
from app.organizations.router import router as organizations_router
from app.storage.local import LocalStorageBackend
from tests.conftest import build_alembic_config

pytestmark = pytest.mark.integration

_SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF"
_SAMPLE_JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
_SAMPLE_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde"
)


@pytest.fixture()
def doc_storage(tmp_path: Path) -> LocalStorageBackend:
    return LocalStorageBackend(root_dir=tmp_path, max_size_bytes=2048)


@pytest.fixture()
def doc_api(
    runtime_session_factory: sessionmaker[Session],
    doc_storage: LocalStorageBackend,
) -> Iterator[TestClient]:
    test_app = FastAPI()
    test_app.include_router(auth_router)
    test_app.include_router(organizations_router)
    test_app.include_router(clients_router)
    test_app.include_router(documents_router)
    test_app.dependency_overrides[get_session_factory] = lambda: runtime_session_factory
    test_app.dependency_overrides[get_auth_settings] = lambda: AuthSettings(
        environment="development",
        cookie_secure=False,
        session_ttl_seconds=3600,
    )
    test_app.dependency_overrides[get_storage_backend] = lambda: doc_storage

    client = TestClient(test_app)
    try:
        yield client
    finally:
        test_app.dependency_overrides.clear()


def _setup_org_and_client(
    api: TestClient,
    *,
    email: str,
    org_name: str,
    client_name: str = "Synthetic Client",
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, str, str]:
    reg = api.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "synthetic-password-123!",
            "organization_name": org_name,
        },
    )
    assert reg.status_code == 201
    user_id = uuid.UUID(reg.json()["user_id"])
    org_id = uuid.UUID(reg.json()["organization_id"])

    login = api.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "synthetic-password-123!"},
    )
    assert login.status_code == 200
    sess_tok = login.cookies["billbridge_session"]
    csrf_tok = login.cookies["billbridge_csrf"]

    api.cookies.clear()
    api.cookies.set("billbridge_session", sess_tok)
    api.cookies.set("billbridge_csrf", csrf_tok)

    c_resp = api.post(
        "/api/v1/clients",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf_tok},
        json={"name": client_name},
    )
    assert c_resp.status_code == 201
    return user_id, org_id, uuid.UUID(c_resp.json()["id"]), sess_tok, csrf_tok


def _stored_files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file() and ".tmp" not in p.parts]


@pytest.mark.parametrize(
    ("filename", "payload", "declared_mime", "expected_mime"),
    [
        ("../../evil/invoice.pdf", _SAMPLE_PDF, "application/pdf", "application/pdf"),
        ("scan.jpg", _SAMPLE_JPG, "image/jpeg", "image/jpeg"),
        ("receipt.png", _SAMPLE_PNG, "image/png", "image/png"),
    ],
)
def test_upload_valid_pdf_jpg_png_creates_document_job_and_outbox_atomically(
    doc_api: TestClient,
    doc_storage: LocalStorageBackend,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    filename: str,
    payload: bytes,
    declared_mime: str,
    expected_mime: str,
) -> None:
    _user_id, org_id, client_id, _sess, csrf = _setup_org_and_client(
        doc_api,
        email=f"upload.{expected_mime.replace('/', '.')}@example.com",
        org_name="Upload Org",
    )

    resp = doc_api.post(
        f"/api/v1/clients/{client_id}/documents",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf},
        files={"file": (filename, payload, declared_mime)},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert "storage_key" not in body
    assert body["mime_type"] == expected_mime
    assert body["size_bytes"] == len(payload)
    assert body["sha256"] == hashlib.sha256(payload).hexdigest()
    assert body["job_status"] == "queued"
    assert "/" not in body["original_name"] and "\\" not in body["original_name"]

    with migration_engine.connect() as conn:
        doc_row = conn.execute(
            text("SELECT storage_key FROM documents WHERE id = :id"),
            {"id": uuid.UUID(body["document_id"])},
        ).one()
        assert doc_storage.exists(doc_row.storage_key) is True

        job_row = conn.execute(
            text("SELECT status, stage, document_id FROM extraction_jobs WHERE id = :id"),
            {"id": uuid.UUID(body["job_id"])},
        ).one()
        assert job_row.status == "queued"
        assert job_row.stage == "queued"
        assert job_row.document_id == uuid.UUID(body["document_id"])

        outbox_row = conn.execute(
            text("SELECT event_type, aggregate_id FROM outbox_events WHERE aggregate_id = :id"),
            {"id": uuid.UUID(body["job_id"])},
        ).one()
        assert outbox_row.event_type == "job.queued"

    with session_scope(runtime_session_factory) as session:
        assert get_tenant_context(session) is None


def test_upload_rejects_spoofed_empty_and_oversized_files(
    doc_api: TestClient,
    doc_storage: LocalStorageBackend,
    migration_engine: Engine,
) -> None:
    _u, org_id, client_id, _sess, csrf = _setup_org_and_client(
        doc_api,
        email="badfiles@example.com",
        org_name="Bad Files Org",
    )
    headers = {"X-Org-Id": str(org_id), "X-CSRF-Token": csrf}

    # MIME spoofing: claims application/pdf, actual bytes are HTML
    r_spoof = doc_api.post(
        f"/api/v1/clients/{client_id}/documents",
        headers=headers,
        files={"file": ("spoof.pdf", b"<html>not pdf</html>", "application/pdf")},
    )
    assert r_spoof.status_code == 415

    # Empty file
    r_empty = doc_api.post(
        f"/api/v1/clients/{client_id}/documents",
        headers=headers,
        files={"file": ("empty.pdf", b"", "application/pdf")},
    )
    assert r_empty.status_code == 400

    # Oversized file (> 2048 bytes)
    r_large = doc_api.post(
        f"/api/v1/clients/{client_id}/documents",
        headers=headers,
        files={"file": ("huge.pdf", b"%PDF-1.4\n" + b"x" * 2050, "application/pdf")},
    )
    assert r_large.status_code == 413

    assert _stored_files(doc_storage.root_dir) == []
    with migration_engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM documents")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM extraction_jobs")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM outbox_events")).scalar_one() == 0


def test_duplicate_content_and_idempotency_key_semantics(
    doc_api: TestClient,
    doc_storage: LocalStorageBackend,
    migration_engine: Engine,
) -> None:
    _u, org_id, client_1_id, _sess, csrf = _setup_org_and_client(
        doc_api,
        email="idem.dup@example.com",
        org_name="Idem Dup Org",
        client_name="Client One",
    )
    c2_resp = doc_api.post(
        "/api/v1/clients",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf},
        json={"name": "Client Two"},
    )
    assert c2_resp.status_code == 201
    client_2_id = uuid.UUID(c2_resp.json()["id"])

    # 1. Initial upload with Idempotency-Key
    r1 = doc_api.post(
        f"/api/v1/clients/{client_1_id}/documents",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf, "Idempotency-Key": "req-001"},
        files={"file": ("inv.pdf", _SAMPLE_PDF, "application/pdf")},
    )
    assert r1.status_code == 201
    b1 = r1.json()
    assert b1["idempotent_replay"] is False
    assert len(_stored_files(doc_storage.root_dir)) == 1

    # 2. Idempotent retry returns original document & job without creating duplicates
    r_retry = doc_api.post(
        f"/api/v1/clients/{client_1_id}/documents",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf, "Idempotency-Key": "req-001"},
        files={"file": ("inv.pdf", _SAMPLE_PDF, "application/pdf")},
    )
    assert r_retry.status_code == 200
    b_retry = r_retry.json()
    assert b_retry["idempotent_replay"] is True
    assert b_retry["document_id"] == b1["document_id"]
    assert b_retry["job_id"] == b1["job_id"]
    assert len(_stored_files(doc_storage.root_dir)) == 1

    # 3. Reusing Idempotency-Key with different payload -> 409 Conflict
    r_idem_conflict = doc_api.post(
        f"/api/v1/clients/{client_1_id}/documents",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf, "Idempotency-Key": "req-001"},
        files={"file": ("other.png", _SAMPLE_PNG, "image/png")},
    )
    assert r_idem_conflict.status_code == 409
    assert len(_stored_files(doc_storage.root_dir)) == 1

    # 4. Duplicate content for same client without Idempotency-Key -> 409 with existing_document_id
    r_dup = doc_api.post(
        f"/api/v1/clients/{client_1_id}/documents",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf},
        files={"file": ("inv_copy.pdf", _SAMPLE_PDF, "application/pdf")},
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["detail"]["existing_document_id"] == b1["document_id"]
    assert len(_stored_files(doc_storage.root_dir)) == 1

    # 5. Same content for DIFFERENT client in same org -> 201 Created
    r_other_client = doc_api.post(
        f"/api/v1/clients/{client_2_id}/documents",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf},
        files={"file": ("inv.pdf", _SAMPLE_PDF, "application/pdf")},
    )
    assert r_other_client.status_code == 201
    assert len(_stored_files(doc_storage.root_dir)) == 2

    # 6. Soft-deleted document does not block re-upload for client_1
    with migration_engine.begin() as conn:
        conn.execute(
            text("UPDATE documents SET deleted_at = now() WHERE id = :id"),
            {"id": uuid.UUID(b1["document_id"])},
        )
    r_reupload = doc_api.post(
        f"/api/v1/clients/{client_1_id}/documents",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf},
        files={"file": ("inv.pdf", _SAMPLE_PDF, "application/pdf")},
    )
    assert r_reupload.status_code == 201
    assert r_reupload.json()["document_id"] != b1["document_id"]


def test_upload_auth_csrf_roles_and_cross_org_isolation(
    doc_api: TestClient,
    doc_storage: LocalStorageBackend,
    migration_engine: Engine,
) -> None:
    user_a_id, org_a_id, client_a_id, sess_a, csrf_a = _setup_org_and_client(
        doc_api,
        email="doc.a@example.com",
        org_name="Doc Org A",
    )
    _u_b, org_b_id, _client_b_id, sess_b, csrf_b = _setup_org_and_client(
        doc_api,
        email="doc.b@example.com",
        org_name="Doc Org B",
    )

    # Unauthenticated -> 401
    doc_api.cookies.clear()
    assert (
        doc_api.post(
            f"/api/v1/clients/{client_a_id}/documents",
            headers={"X-Org-Id": str(org_a_id)},
            files={"file": ("inv.pdf", _SAMPLE_PDF, "application/pdf")},
        ).status_code
        == 401
    )

    # Missing CSRF -> 403
    doc_api.cookies.set("billbridge_session", sess_a)
    doc_api.cookies.set("billbridge_csrf", csrf_a)
    assert (
        doc_api.post(
            f"/api/v1/clients/{client_a_id}/documents",
            headers={"X-Org-Id": str(org_a_id)},
            files={"file": ("inv.pdf", _SAMPLE_PDF, "application/pdf")},
        ).status_code
        == 403
    )

    # Viewer role -> 403
    with migration_engine.begin() as conn:
        conn.execute(
            text("UPDATE memberships SET role = 'viewer' WHERE user_id = :u AND org_id = :o"),
            {"u": user_a_id, "o": org_a_id},
        )
    assert (
        doc_api.post(
            f"/api/v1/clients/{client_a_id}/documents",
            headers={"X-Org-Id": str(org_a_id), "X-CSRF-Token": csrf_a},
            files={"file": ("inv.pdf", _SAMPLE_PDF, "application/pdf")},
        ).status_code
        == 403
    )

    # Cross-org: Org B attempting to upload to Org A's client_id -> 404
    doc_api.cookies.clear()
    doc_api.cookies.set("billbridge_session", sess_b)
    doc_api.cookies.set("billbridge_csrf", csrf_b)
    assert (
        doc_api.post(
            f"/api/v1/clients/{client_a_id}/documents",
            headers={"X-Org-Id": str(org_b_id), "X-CSRF-Token": csrf_b},
            files={"file": ("inv.pdf", _SAMPLE_PDF, "application/pdf")},
        ).status_code
        == 404
    )
    assert _stored_files(doc_storage.root_dir) == []


def test_db_rollback_cleans_up_orphaned_storage_file(
    doc_api: TestClient,
    doc_storage: LocalStorageBackend,
    migration_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _u, org_id, client_id, _sess, csrf = _setup_org_and_client(
        doc_api,
        email="rollback.doc@example.com",
        org_name="Rollback Doc Org",
    )

    from sqlalchemy.orm import Session as OrmSession

    real_flush = OrmSession.flush

    def _fail_on_document_flush(self: OrmSession, *args: object, **kwargs: object) -> None:
        if any(isinstance(obj, Document) for obj in self.new):
            raise SQLAlchemyError("Simulated DB flush failure")
        real_flush(self, *args, **kwargs)

    monkeypatch.setattr(OrmSession, "flush", _fail_on_document_flush)

    resp = doc_api.post(
        f"/api/v1/clients/{client_id}/documents",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf},
        files={"file": ("inv.pdf", _SAMPLE_PDF, "application/pdf")},
    )
    assert resp.status_code == 500
    assert _stored_files(doc_storage.root_dir) == []

    with migration_engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM documents")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM extraction_jobs")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM outbox_events")).scalar_one() == 0


def test_documents_rls_runtime_privileges_and_migration_0008_reversibility(
    migrated_test_db: DatabaseSettings,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    # 1. Without app.org_id, runtime role sees 0 rows across all 4 tables
    with session_scope(runtime_session_factory) as session:
        assert session.query(Document).all() == []
        assert session.query(ExtractionJob).all() == []
        assert session.query(OutboxEvent).all() == []
        assert session.query(UploadIdempotencyKey).all() == []

    # 2. Verify runtime role privileges and non-ownership
    with migration_engine.connect() as conn:
        for tbl in ("documents", "extraction_jobs", "outbox_events", "upload_idempotency_keys"):
            owner = conn.execute(
                text(
                    "SELECT tableowner FROM pg_tables "
                    "WHERE schemaname = 'public' AND tablename = :tbl"
                ),
                {"tbl": tbl},
            ).scalar_one()
            assert owner != migrated_test_db.app_user

            grants = set(
                conn.execute(
                    text(
                        "SELECT privilege_type FROM information_schema.role_table_grants "
                        "WHERE grantee = :app_user AND table_schema = 'public' "
                        "AND table_name = :tbl"
                    ),
                    {"app_user": migrated_test_db.app_user, "tbl": tbl},
                ).scalars()
            )
            if tbl == "upload_idempotency_keys":
                assert grants == {"SELECT", "INSERT"}
            else:
                assert grants == {"SELECT", "INSERT", "UPDATE"}

    # 3. Migration 0008 downgrade to 0007 and re-upgrade to head
    cfg = build_alembic_config(migrated_test_db)
    command.downgrade(cfg, "0007_create_clients_table")
    with migration_engine.connect() as conn:
        remaining = conn.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename IN ('documents', 'extraction_jobs', 'outbox_events', "
                "'upload_idempotency_keys')"
            )
        ).all()
        assert remaining == []

    command.upgrade(cfg, "head")
    with migration_engine.connect() as conn:
        restored = conn.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename IN ('documents', 'extraction_jobs', 'outbox_events', "
                "'upload_idempotency_keys')"
            )
        ).all()
        assert len(restored) == 4
