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
    DocumentValidationResult,
    ExtractionJob,
)
from app.preprocessing.handler import PreprocessingHandler
from app.preprocessing.ocr import OcrWord
from app.preprocessing.schemas import BoundingBox
from app.storage.local import LocalStorageBackend
from app.validation.gstin import compute_gstin_checksum
from app.validation.handler import ValidationHandler
from app.validation.schemas import DocumentValidationResultData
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
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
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
            {"id": org_id, "name": f"Valid Org {org_id.hex[:6]}"},
        )
        conn.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:id, :e, :pw)"),
            {"id": user_id, "e": f"valid.{user_id.hex[:6]}@example.com", "pw": "hash"},
        )
        conn.execute(
            text("INSERT INTO clients (id, org_id, name) VALUES (:id, :org_id, :name)"),
            {"id": client_id, "org_id": org_id, "name": "Valid Client"},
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
    return org_id, doc_id, job_id


def _valid_proposal() -> ExtractedInvoiceProposal:
    gstin = f"29ABCDE1234F1Z{compute_gstin_checksum('29ABCDE1234F1Z')}"
    return ExtractedInvoiceProposal(
        header=InvoiceHeader(
            supplier_name="Synthetic Seller",
            supplier_gstin=gstin,
            invoice_number="INV-2026-001",
            invoice_date=dt.date(2026, 4, 1),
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
            grand_total=Decimal("1180.00"),
            currency="INR",
        ),
    )


def _sample_pdf_bytes() -> bytes:
    gstin = f"29ABCDE1234F1Z{compute_gstin_checksum('29ABCDE1234F1Z')}"
    return build_minimal_pdf(
        [
            f"Synthetic Seller {gstin} INV-2026-001 2026-04-01 "
            "Cloud Accounting 1000.00 90.00 1180.00 INR"
        ]
    )


def test_worker_runs_full_pipeline_through_validation_even_when_invoice_invalid(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    org_id, doc_id, job_id = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=_sample_pdf_bytes()
    )

    invalid_proposal = _valid_proposal()
    invalid_proposal.totals.grand_total = Decimal("9999.00")  # mismatch -> invalid invoice

    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="valid-worker-1"),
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
                provider=FakeExtractionProvider(proposal=invalid_proposal, model_name="fake-v1"),
            ),
            "grounding": GroundingHandler(runtime_session_factory, storage=storage),
            "validation": ValidationHandler(runtime_session_factory, storage=storage),
        },
    )

    assert worker.run_once() is True  # preprocessing -> extraction
    assert worker.run_once() is True  # extraction -> grounding
    assert worker.run_once() is True  # grounding -> validation

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        mid_job = session.get(ExtractionJob, job_id)
        assert mid_job is not None
        assert mid_job.status == "queued"
        assert mid_job.stage == "validation"

    assert worker.run_once() is True  # validation -> completed

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        done_job = session.get(ExtractionJob, job_id)
        assert done_job is not None
        assert done_job.status == "succeeded"
        assert done_job.stage == "completed"

        valid_row = session.query(DocumentValidationResult).filter_by(document_id=doc_id).one()
        assert valid_row.overall_status == "invalid"
        assert valid_row.failed_error_count >= 1
        assert storage.exists(valid_row.artifact_storage_key)

        with storage.open_read(valid_row.artifact_storage_key) as f:
            artifact = DocumentValidationResultData.model_validate_json(f.read())
        assert artifact.summary.overall_status == "invalid"

        # Original extraction and grounding artifacts remain untouched.
        extract_row = session.query(DocumentExtractionResult).filter_by(document_id=doc_id).one()
        ground_row = session.query(DocumentGroundingResult).filter_by(document_id=doc_id).one()
        with storage.open_read(extract_row.structured_artifact_storage_key) as f:
            assert ExtractedInvoiceProposal.model_validate_json(f.read()) == invalid_proposal
        with storage.open_read(ground_row.artifact_storage_key) as f:
            assert DocumentGroundingResultData.model_validate_json(f.read()).document_id == doc_id


def test_validation_idempotent_retry_stale_lease_and_rollback_cleanup(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    org_id, doc_id, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=_sample_pdf_bytes()
    )

    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="valid-retry-1"),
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
                provider=FakeExtractionProvider(proposal=_valid_proposal()),
            ),
            "grounding": GroundingHandler(runtime_session_factory, storage=storage),
            "validation": ValidationHandler(
                runtime_session_factory, storage=storage, lease_timeout_seconds=60
            ),
        },
    )
    assert worker.run_once() is True
    assert worker.run_once() is True
    assert worker.run_once() is True
    assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        first_row = session.query(DocumentValidationResult).filter_by(document_id=doc_id).one()
        assert first_row.overall_status == "valid"
        first_key = first_row.artifact_storage_key

    # Idempotent retry replaces artifact only after commit.
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'validation')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    assert worker.run_once() is True
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        rows = session.query(DocumentValidationResult).filter_by(document_id=doc_id).all()
        assert len(rows) == 1
        second_key = rows[0].artifact_storage_key
        assert second_key != first_key
        assert storage.exists(second_key)
    assert not storage.exists(first_key)

    # Stale lease rejection cleans up new artifact and preserves prior row.
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'validation')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    stale_claim = claim_next_job(runtime_session_factory, worker_id="stale-valid-worker")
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
    handler = ValidationHandler(runtime_session_factory, storage=storage, lease_timeout_seconds=60)
    with pytest.raises(StaleJobLeaseError):
        handler.handle(stale_claim)

    # DB DataError during Transaction 3 rolls back and cleans up new artifact.
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'validation')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    fail_claim = claim_next_job(runtime_session_factory, worker_id="fail-valid-worker")
    assert fail_claim is not None

    from app.validation import handler as validation_handler_mod

    orig_fn = validation_handler_mod.validate_invoice_proposal

    def _corrupt_version(proposal: ExtractedInvoiceProposal, grounding: object) -> object:
        res = orig_fn(proposal, grounding)  # type: ignore[arg-type]
        object.__setattr__(res, "grounding_schema_version", "x" * 64)
        return res

    monkeypatch.setattr(validation_handler_mod, "validate_invoice_proposal", _corrupt_version)
    with pytest.raises(DataError):
        handler.handle(fail_claim)

    valid_dir = tmp_path / "orgs" / str(org_id) / "validations" / str(doc_id)
    files_on_disk = {p.name for p in valid_dir.iterdir() if p.is_file()}
    assert files_on_disk == {Path(second_key).name}


def test_validation_rls_privileges_and_migration_0013_reversibility(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    db_settings: DatabaseSettings,
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    org_id, doc_id, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=_sample_pdf_bytes()
    )

    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="valid-rls-worker"),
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
                provider=FakeExtractionProvider(proposal=_valid_proposal()),
            ),
            "grounding": GroundingHandler(runtime_session_factory, storage=storage),
            "validation": ValidationHandler(runtime_session_factory, storage=storage),
        },
    )
    assert worker.run_once() is True
    assert worker.run_once() is True
    assert worker.run_once() is True
    assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        assert session.query(DocumentValidationResult).all() == []

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, uuid.uuid4())
        assert session.query(DocumentValidationResult).filter_by(document_id=doc_id).all() == []

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        assert session.query(DocumentValidationResult).filter_by(document_id=doc_id).count() == 1

    with migration_engine.connect() as conn:
        privs = (
            conn.execute(
                text(
                    "SELECT privilege_type "
                    "FROM information_schema.role_table_grants "
                    "WHERE grantee = 'billbridge_app' "
                    "AND table_name = 'document_validation_results'"
                )
            )
            .scalars()
            .all()
        )
        assert set(privs) == {"SELECT", "INSERT", "UPDATE"}

    alembic_cfg = build_alembic_config(db_settings)
    command.downgrade(alembic_cfg, "0012_doc_grounding_results")
    with migration_engine.connect() as conn:
        exists_after_down = conn.execute(
            text("SELECT to_regclass('public.document_validation_results')")
        ).scalar_one()
        assert exists_after_down is None

    command.upgrade(alembic_cfg, "head")
    with migration_engine.connect() as conn:
        exists_after_up = conn.execute(
            text("SELECT to_regclass('public.document_validation_results')")
        ).scalar_one()
        assert exists_after_up == "document_validation_results"
