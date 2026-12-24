from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.config import DatabaseSettings, PreprocessingSettings, WorkerSettings
from app.db.session import session_scope
from app.db.tenant import get_tenant_context, set_tenant_context
from app.jobs.service import StaleJobLeaseError, claim_next_job, complete_job, recover_expired_jobs
from app.models import DocumentPreprocessingResult
from app.preprocessing.handler import PreprocessingHandler
from app.preprocessing.ocr import OcrWord
from app.preprocessing.schemas import BoundingBox, OcrEngineUnavailableError, PreprocessedDocument
from app.storage.local import LocalStorageBackend
from app.worker.runner import DocumentWorker
from tests.conftest import build_alembic_config
from tests.test_preprocessing_unit import build_minimal_pdf

pytestmark = pytest.mark.integration


class _DeterministicOcrStub:
    def recognize(self, image: Image.Image, *, timeout_seconds: float) -> list[OcrWord]:
        return [
            OcrWord(
                text="SCANNED_INVOICE",
                bbox=BoundingBox(x0=0.1, y0=0.1, x1=0.5, y1=0.2),
                confidence=0.94,
                line_key=(1, 1, 1),
            )
        ]


def _seed_uploaded_document_and_job(
    migration_engine: Engine,
    storage: LocalStorageBackend,
    *,
    payload: bytes,
    mime_type: str,
    ext: str,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    org_id = uuid.uuid4()
    user_id = uuid.uuid4()
    client_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    job_id = uuid.uuid4()
    storage_key = f"orgs/{org_id}/clients/{client_id}/{doc_id.hex}.{ext}"
    storage.save_bytes(payload, storage_key=storage_key)

    with migration_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO organizations (id, name) VALUES (:id, :name)"),
            {"id": org_id, "name": f"Preproc Org {org_id.hex[:6]}"},
        )
        conn.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:id, :e, :pw)"),
            {"id": user_id, "e": f"preproc.{user_id.hex[:6]}@example.com", "pw": "hash"},
        )
        conn.execute(
            text("INSERT INTO clients (id, org_id, name) VALUES (:id, :org_id, :name)"),
            {"id": client_id, "org_id": org_id, "name": "Preproc Client"},
        )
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
                "orig": f"synthetic.{ext}",
                "mime": mime_type,
                "size": len(payload),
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
    return org_id, doc_id, job_id


def test_worker_preprocesses_digital_pdf_persists_artifact_and_updates_page_count(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=1_000_000)
    pdf_bytes = build_minimal_pdf(
        [
            "BillBridge Invoice 2001 GSTIN 27AAACB1234F1Z5 Total INR 5000",
            "Page 2 Line Items Tax Summary CGST 450 SGST 450",
        ]
    )
    org_id, doc_id, job_id = _seed_uploaded_document_and_job(
        migration_engine,
        storage,
        payload=pdf_bytes,
        mime_type="application/pdf",
        ext="pdf",
    )

    handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_DeterministicOcrStub(),
    )
    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="preproc-worker-1"),
        handler=handler,
    )
    assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        assert get_tenant_context(session) is None
        set_tenant_context(session, org_id)
        row = session.query(DocumentPreprocessingResult).filter_by(document_id=doc_id).one()
        assert row.processing_path == "text_layer"
        assert row.page_count == 2
        assert storage.exists(row.artifact_storage_key) is True

        with storage.open_read(row.artifact_storage_key) as f:
            parsed = PreprocessedDocument.model_validate_json(f.read())
        assert parsed.document_id == doc_id
        assert parsed.page_count == 2
        assert parsed.pages[0].words[0].confidence is None

    with migration_engine.connect() as conn:
        job_row = conn.execute(
            text("SELECT status FROM extraction_jobs WHERE id = :id"),
            {"id": job_id},
        ).one()
        assert job_row.status == "succeeded"

        doc_pages = conn.execute(
            text("SELECT page_count FROM documents WHERE id = :id"),
            {"id": doc_id},
        ).scalar_one()
        assert doc_pages == 2


def test_corrupt_pdf_transitions_to_dead_and_missing_ocr_retries(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=1_000_000)

    # 1. Corrupt PDF -> PermanentJobError -> status='dead'
    _org_bad, _doc_bad, job_bad = _seed_uploaded_document_and_job(
        migration_engine,
        storage,
        payload=b"%PDF-1.4\ncorrupt-payload",
        mime_type="application/pdf",
        ext="pdf",
    )

    class _MissingOcr:
        def recognize(self, image: Image.Image, *, timeout_seconds: float) -> list[OcrWord]:
            raise OcrEngineUnavailableError("Tesseract missing")

    handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_MissingOcr(),
    )
    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="preproc-worker-2"),
        handler=handler,
    )
    assert worker.run_once() is True

    with migration_engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT status FROM extraction_jobs WHERE id = :id"),
                {"id": job_bad},
            ).scalar_one()
            == "dead"
        )

    # 2. Image when Tesseract missing -> TransientJobError -> requeued ('queued')
    _org_img, _doc_img, job_img = _seed_uploaded_document_and_job(
        migration_engine,
        storage,
        payload=b"%PDF-1.4\n1 0 obj\n<< >>\nendobj\n",
        mime_type="image/png",
        ext="png",
    )
    # Write a valid PNG over the storage key
    with migration_engine.connect() as conn:
        key = conn.execute(
            text("SELECT storage_key FROM documents WHERE id = :id"),
            {"id": _doc_img},
        ).scalar_one()
    buf = __import__("io").BytesIO()
    Image.new("RGB", (40, 20), color="white").save(buf, format="PNG")
    storage.save_bytes(buf.getvalue(), storage_key=key)

    assert worker.run_once() is True
    with migration_engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, attempts FROM extraction_jobs WHERE id = :id"),
            {"id": job_img},
        ).one()
        assert row.status == "queued"
        assert row.attempts == 1


def test_stale_worker_cannot_complete_after_lease_recovery(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=1_000_000)
    org_id, _doc_id, job_id = _seed_uploaded_document_and_job(
        migration_engine,
        storage,
        payload=build_minimal_pdf(["BillBridge Invoice 3001 GSTIN 27AAACB1234F1Z5 Total 999"]),
        mime_type="application/pdf",
        ext="pdf",
    )

    claimed = claim_next_job(runtime_session_factory, worker_id="stale-worker")
    assert claimed is not None and claimed.id == job_id

    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE extraction_jobs "
                "SET locked_at = now() - interval '10 minutes' WHERE id = :id"
            ),
            {"id": job_id},
        )
    recover_expired_jobs(runtime_session_factory, lease_timeout_seconds=60)

    with pytest.raises(StaleJobLeaseError):
        complete_job(
            runtime_session_factory,
            org_id=org_id,
            job_id=job_id,
            worker_id="stale-worker",
        )


def test_stale_worker_handler_cannot_overwrite_results_or_delete_newer_artifact(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=1_000_000)
    org_id, doc_id, job_id = _seed_uploaded_document_and_job(
        migration_engine,
        storage,
        payload=build_minimal_pdf(["BillBridge Invoice 4001 GSTIN 27AAACB1234F1Z5 Total 1500"]),
        mime_type="application/pdf",
        ext="pdf",
    )

    # 1. Stale worker claims job, then loses lease and worker-2 completes it.
    stale_claimed = claim_next_job(runtime_session_factory, worker_id="stale-worker")
    assert stale_claimed is not None and stale_claimed.id == job_id

    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE extraction_jobs "
                "SET locked_at = now() - interval '10 minutes' WHERE id = :id"
            ),
            {"id": job_id},
        )
    recover_expired_jobs(runtime_session_factory, lease_timeout_seconds=60)

    healthy_handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_DeterministicOcrStub(),
    )
    healthy_worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="healthy-worker"),
        handler=healthy_handler,
    )
    assert healthy_worker.run_once() is True

    with migration_engine.connect() as conn:
        healthy_row = conn.execute(
            text(
                "SELECT artifact_storage_key, artifact_sha256 "
                "FROM document_preprocessing_results WHERE document_id = :doc_id"
            ),
            {"doc_id": doc_id},
        ).one()

    # 2. Stale worker finishes processing late and attempts handler.handle() -> blocked!
    stale_handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_DeterministicOcrStub(),
    )
    with pytest.raises(StaleJobLeaseError):
        stale_handler.handle(stale_claimed)

    # Verify newer worker's metadata, page_count, and artifact remain untouched,
    # and stale worker's new artifact was deleted on rollback.
    with migration_engine.connect() as conn:
        after_row = conn.execute(
            text(
                "SELECT artifact_storage_key, artifact_sha256 "
                "FROM document_preprocessing_results WHERE document_id = :doc_id"
            ),
            {"doc_id": doc_id},
        ).one()
        assert after_row.artifact_storage_key == healthy_row.artifact_storage_key
        assert after_row.artifact_sha256 == healthy_row.artifact_sha256

        doc_page_count = conn.execute(
            text("SELECT page_count FROM documents WHERE id = :id"),
            {"id": doc_id},
        ).scalar_one()
        assert doc_page_count == 1

    assert storage.exists(healthy_row.artifact_storage_key) is True
    artifact_files = [
        p for p in (tmp_path / "orgs" / str(org_id)).rglob("*.json") if ".tmp" not in p.parts
    ]
    assert len(artifact_files) == 1

    # 3. Also verify stale worker is blocked when job was recovered back to 'queued'
    org_q, doc_q, job_q = _seed_uploaded_document_and_job(
        migration_engine,
        storage,
        payload=build_minimal_pdf(["BillBridge Invoice 4002 GSTIN 27AAACB1234F1Z5 Total 2500"]),
        mime_type="application/pdf",
        ext="pdf",
    )
    stale_claimed_q = claim_next_job(runtime_session_factory, worker_id="stale-worker-q")
    assert stale_claimed_q is not None and stale_claimed_q.id == job_q

    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE extraction_jobs "
                "SET locked_at = now() - interval '10 minutes' WHERE id = :id"
            ),
            {"id": job_q},
        )
    recover_expired_jobs(runtime_session_factory, lease_timeout_seconds=60)

    with pytest.raises(StaleJobLeaseError):
        stale_handler.handle(stale_claimed_q)

    with migration_engine.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT COUNT(*) FROM document_preprocessing_results "
                    "WHERE document_id = :doc_id"
                ),
                {"doc_id": doc_q},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text("SELECT page_count FROM documents WHERE id = :id"),
                {"id": doc_q},
            ).scalar_one()
            is None
        )
    q_artifacts = [
        p for p in (tmp_path / "orgs" / str(org_q)).rglob("*.json") if ".tmp" not in p.parts
    ]
    assert q_artifacts == []


def test_stale_worker_with_expired_lease_cannot_persist_even_before_recovery(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=1_000_000)
    org_id, doc_id, job_id = _seed_uploaded_document_and_job(
        migration_engine,
        storage,
        payload=build_minimal_pdf(["BillBridge Invoice 5001 GSTIN 27AAACB1234F1Z5 Total 3500"]),
        mime_type="application/pdf",
        ext="pdf",
    )

    claimed = claim_next_job(runtime_session_factory, worker_id="slow-worker")
    assert claimed is not None and claimed.id == job_id

    # Expire the lease without calling recover_expired_jobs
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE extraction_jobs "
                "SET locked_at = now() - interval '10 minutes' WHERE id = :id"
            ),
            {"id": job_id},
        )

    handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        lease_timeout_seconds=60,
        ocr_engine=_DeterministicOcrStub(),
    )
    with pytest.raises(StaleJobLeaseError):
        handler.handle(claimed)

    with migration_engine.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT COUNT(*) FROM document_preprocessing_results "
                    "WHERE document_id = :doc_id"
                ),
                {"doc_id": doc_id},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text("SELECT page_count FROM documents WHERE id = :id"),
                {"id": doc_id},
            ).scalar_one()
            is None
        )

    artifacts = [
        p for p in (tmp_path / "orgs" / str(org_id)).rglob("*.json") if ".tmp" not in p.parts
    ]
    assert artifacts == []


def test_lease_expiration_uses_clock_timestamp_after_lock_wait(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    import threading
    import time

    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=1_000_000)
    org_id, doc_id, job_id = _seed_uploaded_document_and_job(
        migration_engine,
        storage,
        payload=build_minimal_pdf(["BillBridge Invoice 6001 GSTIN 27AAACB1234F1Z5 Total 4500"]),
        mime_type="application/pdf",
        ext="pdf",
    )

    claimed = claim_next_job(runtime_session_factory, worker_id="lock-wait-worker")
    assert claimed is not None and claimed.id == job_id

    # Hold a FOR UPDATE lock on the job row for 2.2s while lease_timeout_seconds=1.
    # At BEGIN time the lease is still valid; after lock wait, clock_timestamp() sees expiry.
    lock_acquired = threading.Event()

    def _hold_row_lock() -> None:
        with migration_engine.begin() as conn:
            conn.execute(
                text("SELECT id FROM extraction_jobs WHERE id = :id FOR UPDATE"),
                {"id": job_id},
            )
            lock_acquired.set()
            time.sleep(2.2)

    locker = threading.Thread(target=_hold_row_lock, daemon=True)
    locker.start()
    assert lock_acquired.wait(timeout=5.0)

    handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        lease_timeout_seconds=1,
        ocr_engine=_DeterministicOcrStub(),
    )
    with pytest.raises(StaleJobLeaseError):
        handler.handle(claimed)
    locker.join(timeout=5.0)

    with migration_engine.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT COUNT(*) FROM document_preprocessing_results "
                    "WHERE document_id = :doc_id"
                ),
                {"doc_id": doc_id},
            ).scalar_one()
            == 0
        )
    artifacts = [
        p for p in (tmp_path / "orgs" / str(org_id)).rglob("*.json") if ".tmp" not in p.parts
    ]
    assert artifacts == []


def test_preprocessing_rls_and_migration_0010_reversibility(
    migrated_test_db: DatabaseSettings,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    with session_scope(runtime_session_factory) as session:
        assert session.query(DocumentPreprocessingResult).all() == []

    with migration_engine.connect() as conn:
        grants = set(
            conn.execute(
                text(
                    "SELECT privilege_type FROM information_schema.role_table_grants "
                    "WHERE grantee = :u AND table_schema = 'public' "
                    "AND table_name = 'document_preprocessing_results'"
                ),
                {"u": migrated_test_db.app_user},
            ).scalars()
        )
        assert grants == {"SELECT", "INSERT", "UPDATE"}

    cfg = build_alembic_config(migrated_test_db)
    command.downgrade(cfg, "0009_job_queue_functions")
    with migration_engine.connect() as conn:
        exists = conn.execute(
            text(
                "SELECT 1 FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename = 'document_preprocessing_results'"
            )
        ).fetchone()
        assert exists is None

    command.upgrade(cfg, "head")
