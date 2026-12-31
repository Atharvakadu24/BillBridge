from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import Engine, text
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.config import DatabaseSettings, PreprocessingSettings, WorkerSettings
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
from app.grounding.schemas import DocumentGroundingResultData
from app.jobs.service import StaleJobLeaseError, claim_next_job
from app.models import (
    DocumentExtractionResult,
    DocumentGroundingResult,
    DocumentPreprocessingResult,
    ExtractionJob,
)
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
                text="SCANNED",
                bbox=BoundingBox(x0=0.1, y0=0.1, x1=0.3, y1=0.2),
                confidence=0.95,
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
            {"id": org_id, "name": f"Ground Org {org_id.hex[:6]}"},
        )
        conn.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:id, :e, :pw)"),
            {"id": user_id, "e": f"ground.{user_id.hex[:6]}@example.com", "pw": "hash"},
        )
        conn.execute(
            text("INSERT INTO clients (id, org_id, name) VALUES (:id, :org_id, :name)"),
            {"id": client_id, "org_id": org_id, "name": "Ground Client"},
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


def _sample_proposal() -> ExtractedInvoiceProposal:
    return ExtractedInvoiceProposal(
        header=InvoiceHeader(
            supplier_name="Synthetic Seller",
            supplier_gstin="29ABCDE1234F1Z5",
            invoice_number="INV-2026-001",
            invoice_date=dt.date(2026, 4, 1),
        ),
        line_items=[
            InvoiceLineItem(
                description="Cloud Accounting",
                hsn_sac_code="998314",
                taxable_value=Decimal("1000.00"),
            )
        ],
        totals=InvoiceTotals(
            grand_total=Decimal("1180.00"),
            currency="INR",
        ),
    )


def _sample_pdf_bytes() -> bytes:
    return build_minimal_pdf(
        [
            "Synthetic Seller 29ABCDE1234F1Z5 INV-2026-001 2026-04-01 "
            "Cloud Accounting 998314 1000.00 1180.00 INR"
        ]
    )


def test_worker_runs_preprocessing_extraction_and_grounding_end_to_end(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    pdf_bytes = _sample_pdf_bytes()
    org_id, doc_id, job_id, raw_pdf_key = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=pdf_bytes
    )

    preproc_handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_DeterministicOcrStub(),
    )
    extraction_handler = ExtractionHandler(
        runtime_session_factory,
        storage=storage,
        provider=FakeExtractionProvider(proposal=_sample_proposal(), model_name="fake-v1"),
    )
    grounding_handler = GroundingHandler(runtime_session_factory, storage=storage)

    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="ground-worker-1"),
        stage_handlers={
            "queued": preproc_handler,
            "preprocessing": preproc_handler,
            "extraction": extraction_handler,
            "grounding": grounding_handler,
        },
    )

    # 1. Preprocessing -> extraction
    assert worker.run_once() is True
    # 2. Extraction -> grounding
    assert worker.run_once() is True
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        mid_job = session.get(ExtractionJob, job_id)
        assert mid_job is not None
        assert mid_job.status == "queued"
        assert mid_job.stage == "grounding"
        assert mid_job.attempts == 0
        assert mid_job.finished_at is None
        extract_row = session.query(DocumentExtractionResult).filter_by(document_id=doc_id).one()
        extract_structured_key = extract_row.structured_artifact_storage_key

    # 3. Grounding -> completed
    assert worker.run_once() is True
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        done_job = session.get(ExtractionJob, job_id)
        assert done_job is not None
        assert done_job.status == "succeeded"
        assert done_job.stage == "completed"
        assert done_job.model_used == "fake-v1"
        assert done_job.finished_at is not None

        ground_row = session.query(DocumentGroundingResult).filter_by(document_id=doc_id).one()
        assert ground_row.status == "succeeded"
        assert ground_row.total_fields > 0
        assert ground_row.grounded_count >= 7
        assert ground_row.ungrounded_count == 0
        assert storage.exists(ground_row.artifact_storage_key)

        with storage.open_read(ground_row.artifact_storage_key) as f:
            artifact = DocumentGroundingResultData.model_validate_json(f.read())
        by_path = {field.field_path: field for field in artifact.fields}
        assert by_path["header.supplier_gstin"].status == "grounded"
        assert by_path["totals.grand_total"].status == "grounded"

        # Original extraction proposal and raw PDF remain untouched.
        with storage.open_read(extract_structured_key) as f:
            persisted_proposal = ExtractedInvoiceProposal.model_validate_json(f.read())
        assert persisted_proposal == _sample_proposal()
        preproc_row = session.query(DocumentPreprocessingResult).filter_by(document_id=doc_id).one()
        assert storage.exists(preproc_row.artifact_storage_key)
        assert storage.exists(raw_pdf_key)


def test_grounding_idempotent_retry_replaces_artifact_after_commit(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    org_id, doc_id, _, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=_sample_pdf_bytes()
    )

    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="ground-retry-1"),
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
                provider=FakeExtractionProvider(proposal=_sample_proposal()),
            ),
            "grounding": GroundingHandler(runtime_session_factory, storage=storage),
        },
    )
    assert worker.run_once() is True
    assert worker.run_once() is True
    assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        first_row = session.query(DocumentGroundingResult).filter_by(document_id=doc_id).one()
        first_key = first_row.artifact_storage_key
        assert storage.exists(first_key)

    # Queue a second grounding job -> upserts without duplicate rows and deletes old artifact.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        session.add(
            ExtractionJob(
                id=uuid.uuid4(),
                org_id=org_id,
                document_id=doc_id,
                status="queued",
                stage="grounding",
            )
        )

    assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        rows = session.query(DocumentGroundingResult).filter_by(document_id=doc_id).all()
        assert len(rows) == 1
        assert rows[0].artifact_storage_key != first_key
        assert storage.exists(rows[0].artifact_storage_key)

    assert not storage.exists(first_key)


def test_grounding_stale_lease_and_rollback_clean_up_artifacts_and_preserve_prior(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    org_id, doc_id, job_id, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=_sample_pdf_bytes()
    )

    preproc_handler = PreprocessingHandler(
        runtime_session_factory,
        storage=storage,
        settings=PreprocessingSettings(),
        ocr_engine=_DeterministicOcrStub(),
    )
    extraction_handler = ExtractionHandler(
        runtime_session_factory,
        storage=storage,
        provider=FakeExtractionProvider(proposal=_sample_proposal()),
    )
    grounding_handler = GroundingHandler(
        runtime_session_factory,
        storage=storage,
        lease_timeout_seconds=60,
    )
    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="ground-lease-worker"),
        stage_handlers={
            "queued": preproc_handler,
            "extraction": extraction_handler,
        },
    )
    assert worker.run_once() is True
    assert worker.run_once() is True

    # Manually advance to grounding so we can claim and expire lease.
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'grounding')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )

    stale_claim = claim_next_job(runtime_session_factory, worker_id="stale-ground-worker")
    assert stale_claim is not None
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE extraction_jobs "
                "SET locked_at = now() - interval '10 minutes' "
                "WHERE id = :job_id"
            ),
            {"job_id": stale_claim.id},
        )
    with pytest.raises(StaleJobLeaseError):
        grounding_handler.handle(stale_claim)

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        assert session.query(DocumentGroundingResult).filter_by(document_id=doc_id).count() == 0

    ground_dir = tmp_path / "orgs" / str(org_id) / "groundings" / str(doc_id)
    leftover = [p for p in ground_dir.iterdir() if p.is_file()] if ground_dir.exists() else []
    assert leftover == []

    # Now commit one valid grounding result, then force a DB DataError on a second attempt.
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'grounding')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    valid_claim = claim_next_job(runtime_session_factory, worker_id="valid-ground-worker")
    assert valid_claim is not None
    grounding_handler.handle(valid_claim)

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        prior_row = session.query(DocumentGroundingResult).filter_by(document_id=doc_id).one()
        prior_key = prior_row.artifact_storage_key

    # Force DataError on second attempt by returning an overlong schema_version.
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'grounding')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    fail_claim = claim_next_job(runtime_session_factory, worker_id="fail-ground-worker")
    assert fail_claim is not None

    from app.grounding import handler as grounding_handler_mod

    orig_fn = grounding_handler_mod.ground_invoice_proposal

    def _corrupt_schema_version(proposal: ExtractedInvoiceProposal, preproc: object) -> object:
        res = orig_fn(proposal, preproc)  # type: ignore[arg-type]
        object.__setattr__(res, "extraction_schema_version", "x" * 64)
        return res

    monkeypatch.setattr(grounding_handler_mod, "ground_invoice_proposal", _corrupt_schema_version)
    with pytest.raises(DataError):
        grounding_handler.handle(fail_claim)

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        current_row = session.query(DocumentGroundingResult).filter_by(document_id=doc_id).one()
        assert current_row.artifact_storage_key == prior_key

    files_on_disk = {p.name for p in ground_dir.iterdir() if p.is_file()}
    assert files_on_disk == {Path(prior_key).name}


def test_grounding_rls_privileges_and_migration_0012_reversibility(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    db_settings: DatabaseSettings,
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    org_id, doc_id, _, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=_sample_pdf_bytes()
    )

    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="ground-rls-worker"),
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
                provider=FakeExtractionProvider(proposal=_sample_proposal()),
            ),
            "grounding": GroundingHandler(runtime_session_factory, storage=storage),
        },
    )
    assert worker.run_once() is True
    assert worker.run_once() is True
    assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        assert session.query(DocumentGroundingResult).all() == []

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, uuid.uuid4())
        assert session.query(DocumentGroundingResult).filter_by(document_id=doc_id).all() == []

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        assert session.query(DocumentGroundingResult).filter_by(document_id=doc_id).count() == 1

    with migration_engine.connect() as conn:
        privs = (
            conn.execute(
                text(
                    "SELECT privilege_type "
                    "FROM information_schema.role_table_grants "
                    "WHERE grantee = 'billbridge_app' "
                    "AND table_name = 'document_grounding_results'"
                )
            )
            .scalars()
            .all()
        )
        assert set(privs) == {"SELECT", "INSERT", "UPDATE"}

    alembic_cfg = build_alembic_config(db_settings)
    command.downgrade(alembic_cfg, "0011_doc_extraction_results")
    with migration_engine.connect() as conn:
        exists_after_down = conn.execute(
            text("SELECT to_regclass('public.document_grounding_results')")
        ).scalar_one()
        assert exists_after_down is None

    command.upgrade(alembic_cfg, "head")
    with migration_engine.connect() as conn:
        exists_after_up = conn.execute(
            text("SELECT to_regclass('public.document_grounding_results')")
        ).scalar_one()
        assert exists_after_up == "document_grounding_results"
