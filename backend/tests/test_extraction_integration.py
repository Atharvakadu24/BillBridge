from __future__ import annotations

import json
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.config import DatabaseSettings, PreprocessingSettings, WorkerSettings
from app.db.session import session_scope
from app.db.tenant import set_tenant_context
from app.extraction.fake import FakeExtractionProvider
from app.extraction.handler import ExtractionHandler
from app.extraction.provider import TransientExtractionError
from app.extraction.schemas import (
    ExtractedInvoiceProposal,
    InvoiceHeader,
    InvoiceLineItem,
    InvoiceTotals,
)
from app.jobs.service import StaleJobLeaseError, claim_next_job, recover_expired_jobs
from app.models import DocumentExtractionResult, DocumentPreprocessingResult, ExtractionJob
from app.preprocessing.handler import PreprocessingHandler
from app.preprocessing.ocr import OcrWord
from app.preprocessing.schemas import BoundingBox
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
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, str]:
    org_id = uuid.uuid4()
    user_id = uuid.uuid4()
    client_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    job_id = uuid.uuid4()
    storage_key = f"orgs/{org_id}/clients/{client_id}/{doc_id.hex}.pdf"
    storage.save_bytes(payload, storage_key=storage_key)

    with migration_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO organizations (id, name) VALUES (:id, :name)"),
            {"id": org_id, "name": f"Extract Org {org_id.hex[:6]}"},
        )
        conn.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:id, :e, :pw)"),
            {"id": user_id, "e": f"extract.{user_id.hex[:6]}@example.com", "pw": "hash"},
        )
        conn.execute(
            text("INSERT INTO clients (id, org_id, name) VALUES (:id, :org_id, :name)"),
            {"id": client_id, "org_id": org_id, "name": "Extract Client"},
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
                "orig": "synthetic.pdf",
                "mime": "application/pdf",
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
    return org_id, doc_id, job_id, storage_key


def test_worker_runs_preprocessing_then_extraction_end_to_end(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    pdf_bytes = build_minimal_pdf(["BillBridge Invoice 2001 Synthetic Seller Total INR 1180.00"])
    org_id, doc_id, job_id, raw_pdf_key = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=pdf_bytes
    )

    preproc_handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_DeterministicOcrStub(),
    )
    sample_proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(supplier_name="Synthetic Seller"),
        line_items=[InvoiceLineItem(description="Item 1", taxable_value=Decimal("1000.00"))],
        totals=InvoiceTotals(
            taxable_total=Decimal("1000.00"),
            cgst_total=Decimal("90.00"),
            sgst_total=Decimal("90.00"),
            grand_total=Decimal("1180.00"),
            currency="INR",
        ),
    )
    extraction_handler = ExtractionHandler(
        runtime_session_factory,
        storage=storage,
        provider=FakeExtractionProvider(proposal=sample_proposal),
    )
    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="extract-worker-1", poll_interval_seconds=0.1),
        stage_handlers={
            "queued": preproc_handler,
            "preprocessing": preproc_handler,
            "extraction": extraction_handler,
        },
    )

    # First run: preprocessing advances job to 'extraction' and keeps status 'queued'.
    assert worker.run_once() is True
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        job_after_preproc = session.get(ExtractionJob, job_id)
        assert job_after_preproc is not None
        assert job_after_preproc.last_error is None, (
            f"last_error={job_after_preproc.last_error!r}, attempts={job_after_preproc.attempts}"
        )
        assert job_after_preproc.status == "queued"
        assert job_after_preproc.stage == "extraction"
        assert job_after_preproc.attempts == 0
        assert job_after_preproc.finished_at is None
        preproc_row = session.query(DocumentPreprocessingResult).filter_by(document_id=doc_id).one()
        preproc_artifact_key = preproc_row.artifact_storage_key

    # Second run: extraction completes the job and persists raw + structured artifacts.
    assert worker.run_once() is True
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        job_after_extract = session.get(ExtractionJob, job_id)
        assert job_after_extract is not None
        assert job_after_extract.status == "succeeded"
        assert job_after_extract.stage == "completed"
        assert job_after_extract.attempts == 1
        assert job_after_extract.model_used == "fake-invoice-v1"
        assert job_after_extract.finished_at is not None

        extract_row = session.query(DocumentExtractionResult).filter_by(document_id=doc_id).one()
        assert extract_row.provider_name == "fake"
        assert extract_row.model_name == "fake-invoice-v1"
        assert extract_row.status == "succeeded"
        assert extract_row.attempt_number == 1

        with storage.open_read(extract_row.raw_artifact_storage_key) as f:
            raw_payload = json.loads(f.read().decode("utf-8"))
        assert raw_payload["schema_version"] == "1.0"
        assert raw_payload["totals"]["grand_total"] == "1180.00"

        with storage.open_read(extract_row.structured_artifact_storage_key) as f:
            structured_payload = json.loads(f.read().decode("utf-8"))
        proposal = ExtractedInvoiceProposal.model_validate(structured_payload)
        assert proposal.totals.grand_total == Decimal("1180.00")

    # Original raw PDF and preprocessing artifact remain intact.
    assert storage.exists(raw_pdf_key)
    assert storage.exists(preproc_artifact_key)


def test_extraction_retry_preserves_stage_and_replaces_artifacts_atomically(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    pdf_bytes = build_minimal_pdf(["BillBridge Invoice Retry Test Total INR 1180.00"])
    org_id, doc_id, job_id, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=pdf_bytes
    )

    preproc_handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_DeterministicOcrStub(),
    )
    failing_extraction = ExtractionHandler(
        runtime_session_factory,
        storage=storage,
        provider=FakeExtractionProvider(error=TransientExtractionError("ollama busy")),
    )
    failing_worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="retry-worker", base_backoff_seconds=0.01),
        stage_handlers={
            "queued": preproc_handler,
            "extraction": failing_extraction,
        },
    )

    assert failing_worker.run_once() is True  # preprocessing
    assert failing_worker.run_once() is True  # extraction fails transiently

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        job = session.get(ExtractionJob, job_id)
        assert job is not None
        assert job.status == "queued"
        assert job.stage == "extraction"
        assert job.attempts == 1
        assert "ollama busy" in (job.last_error or "")
        assert session.query(DocumentPreprocessingResult).filter_by(document_id=doc_id).count() == 1
        assert session.query(DocumentExtractionResult).filter_by(document_id=doc_id).count() == 0

    # Retry succeeds and creates extraction row.
    with migration_engine.begin() as conn:
        conn.execute(
            text("UPDATE extraction_jobs SET run_after = now() WHERE id = :job_id"),
            {"job_id": job_id},
        )

    succeeding_extraction = ExtractionHandler(
        runtime_session_factory,
        storage=storage,
        provider=FakeExtractionProvider(model_name="fake-v1"),
    )
    succeeding_worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="retry-worker", base_backoff_seconds=0.01),
        stage_handlers={"extraction": succeeding_extraction},
    )
    assert succeeding_worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        first_row = session.query(DocumentExtractionResult).filter_by(document_id=doc_id).one()
        first_raw_key = first_row.raw_artifact_storage_key
        first_structured_key = first_row.structured_artifact_storage_key
        assert storage.exists(first_raw_key)
        assert storage.exists(first_structured_key)

    # Re-run extraction via a new queued extraction job for the same document -> upserts cleanly
    # and deletes old artifacts after commit.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        re_job = ExtractionJob(
            id=uuid.uuid4(),
            org_id=org_id,
            document_id=doc_id,
            status="queued",
            stage="extraction",
        )
        session.add(re_job)

    second_extraction = ExtractionHandler(
        runtime_session_factory,
        storage=storage,
        provider=FakeExtractionProvider(model_name="fake-v2"),
    )
    second_worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="retry-worker-2"),
        stage_handlers={"extraction": second_extraction},
    )
    assert second_worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        rows = session.query(DocumentExtractionResult).filter_by(document_id=doc_id).all()
        assert len(rows) == 1
        assert rows[0].model_name == "fake-v2"
        assert rows[0].raw_artifact_storage_key != first_raw_key
        assert rows[0].structured_artifact_storage_key != first_structured_key
        assert storage.exists(rows[0].raw_artifact_storage_key)
        assert storage.exists(rows[0].structured_artifact_storage_key)

    assert not storage.exists(first_raw_key)
    assert not storage.exists(first_structured_key)


def test_stale_worker_lease_and_rollback_clean_up_extraction_artifacts(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    pdf_bytes = build_minimal_pdf(["BillBridge Lease Test Invoice Total INR 1180.00"])
    org_id, doc_id, job_id, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=pdf_bytes
    )

    preproc_handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_DeterministicOcrStub(),
    )
    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="lease-preproc"),
        stage_handlers={"queued": preproc_handler},
    )
    assert worker.run_once() is True

    claimed = claim_next_job(runtime_session_factory, worker_id="stale-worker")
    assert claimed is not None
    assert claimed.id == job_id

    # Expire the lease without recovering or reclaiming.
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE extraction_jobs "
                "SET locked_at = now() - interval '10 minutes' "
                "WHERE id = :job_id"
            ),
            {"job_id": job_id},
        )

    extraction_handler = ExtractionHandler(
        runtime_session_factory,
        storage=storage,
        provider=FakeExtractionProvider(),
        lease_timeout_seconds=60,
    )
    with pytest.raises(StaleJobLeaseError):
        extraction_handler.handle(claimed)

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        assert session.query(DocumentExtractionResult).filter_by(document_id=doc_id).count() == 0

    # No orphan extraction artifacts left on disk.
    extract_dir = tmp_path / "orgs" / str(org_id) / "extractions"
    leftover = list(extract_dir.rglob("*")) if extract_dir.exists() else []
    assert [p for p in leftover if p.is_file()] == []


def test_extraction_results_rls_privileges_and_migration_0011_reversibility(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    db_settings: DatabaseSettings,
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    pdf_bytes = build_minimal_pdf(["BillBridge Tenant A Invoice Total INR 1180.00"])
    org_id, doc_id, _, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=pdf_bytes
    )

    preproc_handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_DeterministicOcrStub(),
    )
    sample_proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(supplier_name="Synthetic Seller"),
        line_items=[InvoiceLineItem(description="Item 1", taxable_value=Decimal("1000.00"))],
        totals=InvoiceTotals(
            taxable_total=Decimal("1000.00"),
            cgst_total=Decimal("90.00"),
            sgst_total=Decimal("90.00"),
            grand_total=Decimal("1180.00"),
            currency="INR",
        ),
    )
    extraction_handler = ExtractionHandler(
        runtime_session_factory,
        storage=storage,
        provider=FakeExtractionProvider(proposal=sample_proposal),
    )
    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="rls-worker"),
        stage_handlers={
            "queued": preproc_handler,
            "extraction": extraction_handler,
        },
    )
    assert worker.run_once() is True
    assert worker.run_once() is True

    # Without tenant context, RLS returns zero rows.
    with session_scope(runtime_session_factory) as session:
        assert session.query(DocumentExtractionResult).all() == []

    # Under a different tenant context, org A's extraction result is invisible.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, uuid.uuid4())
        assert session.query(DocumentExtractionResult).filter_by(document_id=doc_id).all() == []

    # Under org A's tenant context, the row is visible.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        assert session.query(DocumentExtractionResult).filter_by(document_id=doc_id).count() == 1

    # Verify billbridge_app has only SELECT, INSERT, UPDATE on document_extraction_results.
    with migration_engine.connect() as conn:
        privs = (
            conn.execute(
                text(
                    "SELECT privilege_type "
                    "FROM information_schema.role_table_grants "
                    "WHERE grantee = 'billbridge_app' "
                    "AND table_name = 'document_extraction_results'"
                )
            )
            .scalars()
            .all()
        )
        assert set(privs) == {"SELECT", "INSERT", "UPDATE"}

    # Verify migration 0011 downgrade -> upgrade reversibility.
    alembic_cfg = build_alembic_config(db_settings)
    command.downgrade(alembic_cfg, "0010_doc_preprocessing_results")
    with migration_engine.connect() as conn:
        exists_after_down = conn.execute(
            text("SELECT to_regclass('public.document_extraction_results')")
        ).scalar_one()
        assert exists_after_down is None

    command.upgrade(alembic_cfg, "head")
    with migration_engine.connect() as conn:
        exists_after_up = conn.execute(
            text("SELECT to_regclass('public.document_extraction_results')")
        ).scalar_one()
        assert exists_after_up == "document_extraction_results"


def test_extraction_crash_before_complete_job_recovers_and_retries_idempotently(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    pdf_bytes = build_minimal_pdf(["BillBridge Crash Recovery Invoice Total INR 1180.00"])
    org_id, doc_id, job_id, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=pdf_bytes
    )

    preproc_handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_DeterministicOcrStub(),
    )
    first_proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(supplier_name="Crash Test v1"),
        totals=InvoiceTotals(grand_total=Decimal("100.00"), currency="INR"),
    )
    extraction_v1 = ExtractionHandler(
        runtime_session_factory,
        storage=storage,
        provider=FakeExtractionProvider(proposal=first_proposal, model_name="fake-v1"),
    )
    worker_preproc = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="crash-worker-1"),
        stage_handlers={"queued": preproc_handler, "extraction": extraction_v1},
    )
    assert worker_preproc.run_once() is True  # queued -> extraction

    # Simulate complete_job() failing after ExtractionHandler.handle() already committed.
    from app.worker import runner as worker_runner

    original_complete_job = worker_runner.complete_job
    monkeypatch.setattr(
        worker_runner,
        "complete_job",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("simulated crash before complete")),
    )
    assert worker_preproc.run_once() is True

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        stuck_job = session.get(ExtractionJob, job_id)
        assert stuck_job is not None
        assert stuck_job.status == "running"
        assert stuck_job.stage == "extraction"
        committed_row = session.query(DocumentExtractionResult).filter_by(document_id=doc_id).one()
        first_raw_key = committed_row.raw_artifact_storage_key
        first_structured_key = committed_row.structured_artifact_storage_key
        assert storage.exists(first_raw_key)
        assert storage.exists(first_structured_key)

    # Restore complete_job, expire the lease, recover, and retry with v2.
    monkeypatch.setattr(worker_runner, "complete_job", original_complete_job)
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE extraction_jobs "
                "SET locked_at = now() - interval '10 minutes' "
                "WHERE id = :job_id"
            ),
            {"job_id": job_id},
        )
    recovered = recover_expired_jobs(runtime_session_factory, lease_timeout_seconds=60)
    assert [r.id for r in recovered] == [job_id]

    second_proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(supplier_name="Crash Test v2"),
        totals=InvoiceTotals(grand_total=Decimal("200.00"), currency="INR"),
    )
    extraction_v2 = ExtractionHandler(
        runtime_session_factory,
        storage=storage,
        provider=FakeExtractionProvider(proposal=second_proposal, model_name="fake-v2"),
    )
    worker_retry = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="crash-worker-2"),
        stage_handlers={"queued": preproc_handler, "extraction": extraction_v2},
    )
    assert worker_retry.run_once() is True  # recovered job re-runs preprocessing -> extraction
    assert worker_retry.run_once() is True  # extraction -> completed

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        done_job = session.get(ExtractionJob, job_id)
        assert done_job is not None
        assert done_job.last_error is None, done_job.last_error
        assert done_job.status == "succeeded"
        assert done_job.stage == "completed"
        final_row = session.query(DocumentExtractionResult).filter_by(document_id=doc_id).one()
        assert final_row.model_name == "fake-v2"
        with storage.open_read(final_row.structured_artifact_storage_key) as f:
            parsed = ExtractedInvoiceProposal.model_validate_json(f.read())
        assert parsed.header.supplier_name == "Crash Test v2"
        assert parsed.totals.grand_total == Decimal("200.00")

    assert not storage.exists(first_raw_key)
    assert not storage.exists(first_structured_key)


def test_extraction_db_flush_failure_rolls_back_new_artifacts_and_preserves_prior_result(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    pdf_bytes = build_minimal_pdf(["BillBridge Rollback Safety Invoice Total INR 1180.00"])
    org_id, doc_id, _, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=pdf_bytes
    )

    preproc_handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_DeterministicOcrStub(),
    )
    initial_proposal = ExtractedInvoiceProposal(
        header=InvoiceHeader(supplier_name="Committed Seller"),
        totals=InvoiceTotals(grand_total=Decimal("500.00"), currency="INR"),
    )
    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="rollback-worker-1"),
        stage_handlers={
            "queued": preproc_handler,
            "extraction": ExtractionHandler(
                runtime_session_factory,
                storage=storage,
                provider=FakeExtractionProvider(proposal=initial_proposal, model_name="fake-v1"),
            ),
        },
    )
    assert worker.run_once() is True  # preprocessing
    assert worker.run_once() is True  # initial extraction committed

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        prior_row = session.query(DocumentExtractionResult).filter_by(document_id=doc_id).one()
        prior_raw_key = prior_row.raw_artifact_storage_key
        prior_structured_key = prior_row.structured_artifact_storage_key

    # Queue a new extraction job with an invalid provider_name (>64 chars) to trigger DB failure
    # during Transaction 3 after both new artifacts have already been written to storage.
    new_job_id = uuid.uuid4()
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        session.add(
            ExtractionJob(
                id=new_job_id,
                org_id=org_id,
                document_id=doc_id,
                status="queued",
                stage="extraction",
            )
        )

    claimed = claim_next_job(runtime_session_factory, worker_id="rollback-worker-2")
    assert claimed is not None
    assert claimed.id == new_job_id

    bad_provider = FakeExtractionProvider(model_name="fake-v2")
    bad_provider.provider_name = "x" * 100  # exceeds String(64) column -> DB error on execute
    failing_handler = ExtractionHandler(
        runtime_session_factory,
        storage=storage,
        provider=bad_provider,
    )
    from sqlalchemy.exc import DataError

    with pytest.raises(DataError):
        failing_handler.handle(claimed)

    # Prior committed row and its artifacts remain intact; no orphan new artifacts remain.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        current_row = session.query(DocumentExtractionResult).filter_by(document_id=doc_id).one()
        assert current_row.model_name == "fake-v1"
        assert current_row.raw_artifact_storage_key == prior_raw_key
        assert current_row.structured_artifact_storage_key == prior_structured_key

    assert storage.exists(prior_raw_key)
    assert storage.exists(prior_structured_key)
    extract_dir = tmp_path / "orgs" / str(org_id) / "extractions" / str(doc_id)
    files_on_disk = {p.name for p in extract_dir.iterdir() if p.is_file()}
    assert files_on_disk == {Path(prior_raw_key).name, Path(prior_structured_key).name}
