from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import Engine, text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.confidence.handler import ConfidenceHandler
from app.confidence.schemas import DocumentConfidenceResultData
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
from app.jobs.service import StaleJobLeaseError, claim_next_job
from app.models import DocumentConfidenceResult, ExtractionJob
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
            {"id": org_id, "name": f"Conf Org {org_id.hex[:6]}"},
        )
        conn.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:id, :e, :pw)"),
            {"id": user_id, "e": f"conf.{user_id.hex[:6]}@example.com", "pw": "hash"},
        )
        conn.execute(
            text("INSERT INTO clients (id, org_id, name) VALUES (:id, :org_id, :name)"),
            {"id": client_id, "org_id": org_id, "name": "Conf Client"},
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
            "Cloud Accounting 1 1000.00 18 90.00 1180.00 INR"
        ]
    )


def test_worker_runs_full_pipeline_through_confidence_and_routing(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    org_id, doc_id, job_id = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=_sample_pdf_bytes()
    )

    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="conf-worker-1"),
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
                provider=FakeExtractionProvider(proposal=_valid_proposal(), model_name="fake-v1"),
            ),
            "grounding": GroundingHandler(runtime_session_factory, storage=storage),
            "validation": ValidationHandler(runtime_session_factory, storage=storage),
            "confidence": ConfidenceHandler(runtime_session_factory, storage=storage),
        },
    )

    assert worker.run_once() is True  # preprocessing -> extraction
    assert worker.run_once() is True  # extraction -> grounding
    assert worker.run_once() is True  # grounding -> validation
    assert worker.run_once() is True  # validation -> confidence

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        mid_job = session.get(ExtractionJob, job_id)
        assert mid_job is not None
        assert mid_job.status == "queued"
        assert mid_job.stage == "confidence"

    assert worker.run_once() is True  # confidence -> completed

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        done_job = session.get(ExtractionJob, job_id)
        assert done_job is not None
        assert done_job.status == "succeeded"
        assert done_job.stage == "completed"

        conf_row = session.query(DocumentConfidenceResult).filter_by(document_id=doc_id).one()
        assert conf_row.routing_outcome in {
            "auto_approval_eligible",
            "manual_review_required",
        }
        assert storage.exists(conf_row.artifact_storage_key)

        with storage.open_read(conf_row.artifact_storage_key) as f:
            artifact = DocumentConfidenceResultData.model_validate_json(f.read())
        assert artifact.routing.approved is False
        assert artifact.summary.evaluated_field_count > 0


def test_confidence_idempotent_retry_stale_lease_and_rollback_cleanup(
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
        settings=WorkerSettings(worker_id="conf-retry-1"),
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
            "confidence": ConfidenceHandler(
                runtime_session_factory, storage=storage, lease_timeout_seconds=60
            ),
        },
    )
    for _ in range(5):
        assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        first_row = session.query(DocumentConfidenceResult).filter_by(document_id=doc_id).one()
        first_key = first_row.artifact_storage_key

    # Idempotent retry replaces artifact only after commit.
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'confidence')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    assert worker.run_once() is True
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        rows = session.query(DocumentConfidenceResult).filter_by(document_id=doc_id).all()
        assert len(rows) == 1
        second_key = rows[0].artifact_storage_key
        assert second_key != first_key
        assert storage.exists(second_key)
    assert not storage.exists(first_key)

    # Stale lease rejection cleans up new artifact.
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'confidence')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    stale_claim = claim_next_job(runtime_session_factory, worker_id="stale-conf-worker")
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
    handler = ConfidenceHandler(runtime_session_factory, storage=storage, lease_timeout_seconds=60)
    with pytest.raises(StaleJobLeaseError):
        handler.handle(stale_claim)

    # DB DataError during Transaction 3 rolls back and cleans up new artifact.
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'confidence')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    fail_claim = claim_next_job(runtime_session_factory, worker_id="fail-conf-worker")
    assert fail_claim is not None

    from app.confidence import handler as conf_handler_mod

    orig_fn = conf_handler_mod.evaluate_confidence_and_routing

    def _corrupt_version(*args: object, **kwargs: object) -> object:
        res = orig_fn(*args, **kwargs)  # type: ignore[arg-type]
        object.__setattr__(res, "validation_schema_version", "x" * 64)
        return res

    monkeypatch.setattr(conf_handler_mod, "evaluate_confidence_and_routing", _corrupt_version)
    with pytest.raises(DataError):
        handler.handle(fail_claim)

    conf_dir = tmp_path / "orgs" / str(org_id) / "confidence" / str(doc_id)
    files_on_disk = {p.name for p in conf_dir.iterdir() if p.is_file()}
    assert files_on_disk == {Path(second_key).name}


def test_confidence_rls_privileges_and_migration_0014_reversibility(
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
        settings=WorkerSettings(worker_id="conf-rls-worker"),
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
            "confidence": ConfidenceHandler(runtime_session_factory, storage=storage),
        },
    )
    for _ in range(5):
        assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        assert session.query(DocumentConfidenceResult).all() == []

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, uuid.uuid4())
        assert session.query(DocumentConfidenceResult).filter_by(document_id=doc_id).all() == []

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        assert session.query(DocumentConfidenceResult).filter_by(document_id=doc_id).count() == 1

    with migration_engine.connect() as conn:
        privs = (
            conn.execute(
                text(
                    "SELECT privilege_type "
                    "FROM information_schema.role_table_grants "
                    "WHERE grantee = 'billbridge_app' "
                    "AND table_name = 'document_confidence_results'"
                )
            )
            .scalars()
            .all()
        )
        assert set(privs) == {"SELECT", "INSERT", "UPDATE"}

    alembic_cfg = build_alembic_config(db_settings)
    command.downgrade(alembic_cfg, "0013_doc_validation_results")
    with migration_engine.connect() as conn:
        exists_after_down = conn.execute(
            text("SELECT to_regclass('public.document_confidence_results')")
        ).scalar_one()
        assert exists_after_down is None

    command.upgrade(alembic_cfg, "head")
    with migration_engine.connect() as conn:
        exists_after_up = conn.execute(
            text("SELECT to_regclass('public.document_confidence_results')")
        ).scalar_one()
        assert exists_after_up == "document_confidence_results"


def test_confidence_score_check_constraints_and_migration_0015_reversibility(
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
        settings=WorkerSettings(worker_id="conf-bounds-worker"),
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
            "confidence": ConfidenceHandler(runtime_session_factory, storage=storage),
        },
    )
    for _ in range(5):
        assert worker.run_once() is True

    # Valid boundaries (0.0000, 1.0000), intermediate (0.5432), and NULLs are accepted.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        row = session.query(DocumentConfidenceResult).filter_by(document_id=doc_id).one()
        row.mean_field_score = Decimal("0.0000")
        row.min_field_score = Decimal("1.0000")
        row.required_min_score = Decimal("0.5432")
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        row = session.query(DocumentConfidenceResult).filter_by(document_id=doc_id).one()
        assert row.mean_field_score == Decimal("0.0000")
        assert row.min_field_score == Decimal("1.0000")
        assert row.required_min_score == Decimal("0.5432")
        row.mean_field_score = None
        row.min_field_score = None
        row.required_min_score = None

    # Negative and > 1.0000 values are rejected by PostgreSQL CHECK constraints.
    for col_name, bad_val in (
        ("mean_field_score", Decimal("-0.0001")),
        ("mean_field_score", Decimal("1.0001")),
        ("min_field_score", Decimal("-0.0001")),
        ("min_field_score", Decimal("1.0001")),
        ("required_min_score", Decimal("-0.0001")),
        ("required_min_score", Decimal("1.0001")),
    ):
        with pytest.raises(IntegrityError):
            with session_scope(runtime_session_factory) as session:
                set_tenant_context(session, org_id)
                row = session.query(DocumentConfidenceResult).filter_by(document_id=doc_id).one()
                setattr(row, col_name, bad_val)

    # Migration 0015 downgrade -> re-upgrade preserves table and re-applies constraints.
    alembic_cfg = build_alembic_config(db_settings)
    command.downgrade(alembic_cfg, "0014_doc_confidence_results")
    with migration_engine.connect() as conn:
        count_down = conn.execute(
            text(
                "SELECT count(*) FROM pg_constraint "
                "WHERE conname LIKE 'ck_document_confidence_results_%_score_range'"
            )
        ).scalar_one()
        assert count_down == 0

    command.upgrade(alembic_cfg, "head")
    with migration_engine.connect() as conn:
        count_up = conn.execute(
            text(
                "SELECT count(*) FROM pg_constraint "
                "WHERE conname LIKE 'ck_document_confidence_results_%_score_range'"
            )
        ).scalar_one()
        assert count_up == 3
