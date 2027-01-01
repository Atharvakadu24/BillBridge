from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.confidence.handler import ConfidenceHandler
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
from app.invoices.handler import InvoiceMaterializationHandler
from app.jobs.service import StaleJobLeaseError, claim_next_job
from app.models import (
    DocumentConfidenceResult,
    DocumentExtractionResult,
    DocumentGroundingResult,
    DocumentValidationResult,
    ExtractionJob,
    Invoice,
    InvoiceLine,
)
from app.preprocessing.handler import PreprocessingHandler
from app.preprocessing.ocr import OcrWord
from app.preprocessing.schemas import BoundingBox
from app.storage.local import LocalStorageBackend
from app.validation.gstin import compute_gstin_checksum
from app.validation.handler import ValidationHandler
from app.worker.handler import PermanentJobError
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
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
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
            {"id": org_id, "name": f"Inv Org {org_id.hex[:6]}"},
        )
        conn.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:id, :e, :pw)"),
            {"id": user_id, "e": f"inv.{user_id.hex[:6]}@example.com", "pw": "hash"},
        )
        conn.execute(
            text("INSERT INTO clients (id, org_id, name) VALUES (:id, :org_id, :name)"),
            {"id": client_id, "org_id": org_id, "name": "Inv Client"},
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
    return org_id, client_id, doc_id, job_id


def _valid_proposal() -> ExtractedInvoiceProposal:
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
                hsn_sac_code="998314",
                quantity=Decimal("2"),
                unit="NOS",
                rate=Decimal("500.00"),
                taxable_value=Decimal("1000.00"),
                tax_rate=Decimal("18"),
                cgst_amount=Decimal("90.00"),
                sgst_amount=Decimal("90.00"),
            ),
            InvoiceLineItem(
                description="Support Addon",
                hsn_sac_code="998311",
                quantity=Decimal("1.500"),
                unit="HRS",
                rate=Decimal("100.00"),
                taxable_value=Decimal("150.00"),
                tax_rate=Decimal("18"),
                cgst_amount=Decimal("13.50"),
                sgst_amount=Decimal("13.50"),
            ),
        ],
        totals=InvoiceTotals(
            taxable_total=Decimal("1150.00"),
            cgst_total=Decimal("103.50"),
            sgst_total=Decimal("103.50"),
            round_off=Decimal("0.00"),
            grand_total=Decimal("1357.00"),
            currency="INR",
        ),
    )


def _sample_pdf_bytes() -> bytes:
    gstin = f"29ABCDE1234F1Z{compute_gstin_checksum('29ABCDE1234F1Z')}"
    return build_minimal_pdf(
        [
            f"Synthetic Seller {gstin} INV-2027-001 2027-01-01 "
            "Cloud Accounting 998314 2 NOS 500.00 1000.00 18 90.00 "
            "Support Addon 998311 1.500 HRS 100.00 150.00 13.50 "
            "1150.00 103.50 0.00 1357.00 INR"
        ]
    )


def _build_full_worker(
    runtime_session_factory: sessionmaker[Session],
    storage: LocalStorageBackend,
    *,
    worker_id: str,
    proposal: ExtractedInvoiceProposal,
) -> DocumentWorker:
    return DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id=worker_id),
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
            "invoice": InvoiceMaterializationHandler(
                runtime_session_factory, storage=storage, lease_timeout_seconds=60
            ),
        },
    )


def test_full_pipeline_materializes_canonical_invoice_and_ordered_lines(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    proposal = _valid_proposal()
    org_id, client_id, doc_id, job_id = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=_sample_pdf_bytes()
    )

    worker = _build_full_worker(
        runtime_session_factory, storage, worker_id="inv-worker-1", proposal=proposal
    )
    for _ in range(6):
        assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        done_job = session.get(ExtractionJob, job_id)
        assert done_job is not None
        assert done_job.status == "succeeded"
        assert done_job.stage == "completed"

        extract_row = session.query(DocumentExtractionResult).filter_by(document_id=doc_id).one()
        ground_row = session.query(DocumentGroundingResult).filter_by(document_id=doc_id).one()
        valid_row = session.query(DocumentValidationResult).filter_by(document_id=doc_id).one()
        conf_row = session.query(DocumentConfidenceResult).filter_by(document_id=doc_id).one()

        inv = session.query(Invoice).filter_by(document_id=doc_id).one()
        assert inv.org_id == org_id
        assert inv.client_id == client_id
        assert inv.extraction_result_id == extract_row.id
        assert inv.grounding_result_id == ground_row.id
        assert inv.validation_result_id == valid_row.id
        assert inv.confidence_result_id == conf_row.id
        assert inv.status != "approved"
        assert inv.approved_by is None
        assert inv.approved_at is None
        assert inv.version == 1
        assert inv.taxable_total_paise == 115000
        assert inv.cgst_total_paise == 10350
        assert inv.sgst_total_paise == 10350
        assert inv.igst_total_paise is None
        assert inv.round_off_paise == 0
        assert inv.grand_total_paise == 135700
        assert inv.currency == "INR"

        lines = (
            session.query(InvoiceLine)
            .filter_by(invoice_id=inv.id)
            .order_by(InvoiceLine.line_number)
            .all()
        )
        assert [ln.line_number for ln in lines] == [1, 2]
        assert lines[0].description == "Cloud Accounting"
        assert lines[0].rate_paise == 50000
        assert lines[0].taxable_value_paise == 100000
        assert lines[1].quantity == Decimal("1.500000")
        assert lines[1].cgst_amount_paise == 1350

        # Original AI extraction proposal artifact remains untouched.
        with storage.open_read(extract_row.structured_artifact_storage_key) as f:
            assert ExtractedInvoiceProposal.model_validate_json(f.read()) == proposal


def test_invoice_idempotent_retry_approved_guard_missing_prereq_and_stale_lease(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    org_id, _, doc_id, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=_sample_pdf_bytes()
    )

    worker = _build_full_worker(
        runtime_session_factory,
        storage,
        worker_id="inv-retry-1",
        proposal=_valid_proposal(),
    )
    for _ in range(6):
        assert worker.run_once() is True

    # Idempotent retry with identical upstream results is a no-op (no version increment).
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'invoice')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        invs = session.query(Invoice).filter_by(document_id=doc_id).all()
        assert len(invs) == 1
        assert invs[0].version == 1
        assert session.query(InvoiceLine).filter_by(invoice_id=invs[0].id).count() == 2

    # Stale lease rejection does not modify Invoice.
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'invoice')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    stale_claim = claim_next_job(runtime_session_factory, worker_id="stale-inv-worker")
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
    handler = InvoiceMaterializationHandler(
        runtime_session_factory, storage=storage, lease_timeout_seconds=60
    )
    with pytest.raises(StaleJobLeaseError):
        handler.handle(stale_claim)

    # Manually modified invoice (version > 1) cannot be overwritten by a late retry.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        inv = session.query(Invoice).filter_by(document_id=doc_id).one()
        inv.version = 2
        inv.supplier_name = "Accountant Corrected Seller"
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'invoice')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    modified_claim = claim_next_job(runtime_session_factory, worker_id="modified-inv-worker")
    assert modified_claim is not None
    with pytest.raises(PermanentJobError, match="manually modified"):
        handler.handle(modified_claim)
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        inv_after = session.query(Invoice).filter_by(document_id=doc_id).one()
        assert inv_after.supplier_name == "Accountant Corrected Seller"
        assert inv_after.version == 2

    # Approved invoice cannot be overwritten by a late retry.
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        inv = session.query(Invoice).filter_by(document_id=doc_id).one()
        inv.status = "approved"
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO extraction_jobs (id, org_id, document_id, status, stage) "
                "VALUES (:id, :org_id, :doc_id, 'queued', 'invoice')"
            ),
            {"id": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
        )
    approved_claim = claim_next_job(runtime_session_factory, worker_id="approved-inv-worker")
    assert approved_claim is not None
    with pytest.raises(PermanentJobError, match="finalized invoice"):
        handler.handle(approved_claim)

    # Missing confidence result raises PermanentJobError.
    org2, _, doc2, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=_sample_pdf_bytes()
    )
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE extraction_jobs SET stage = 'invoice' "
                "WHERE org_id = :org_id AND document_id = :doc_id"
            ),
            {"org_id": org2, "doc_id": doc2},
        )
    missing_claim = claim_next_job(runtime_session_factory, worker_id="missing-prereq-worker")
    assert missing_claim is not None
    with pytest.raises(PermanentJobError, match="missing"):
        handler.handle(missing_claim)


def test_invoices_rls_composite_fk_privileges_and_migration_0016_reversibility(
    tmp_path: Path,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    db_settings: DatabaseSettings,
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=5_000_000)
    org_id, _, doc_id, _ = _seed_uploaded_document_and_job(
        migration_engine, storage, payload=_sample_pdf_bytes()
    )

    worker = _build_full_worker(
        runtime_session_factory,
        storage,
        worker_id="inv-rls-worker",
        proposal=_valid_proposal(),
    )
    for _ in range(6):
        assert worker.run_once() is True

    with session_scope(runtime_session_factory) as session:
        assert session.query(Invoice).all() == []
        assert session.query(InvoiceLine).all() == []

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, uuid.uuid4())
        assert session.query(Invoice).filter_by(document_id=doc_id).all() == []

    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        inv = session.query(Invoice).filter_by(document_id=doc_id).one()
        assert session.query(InvoiceLine).filter_by(invoice_id=inv.id).count() == 2

    # Composite FK blocks cross-tenant client_id reference even under migration role.
    with pytest.raises(IntegrityError):
        with migration_engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE invoices SET client_id = :bad_client "
                    "WHERE org_id = :org_id AND document_id = :doc_id"
                ),
                {"bad_client": uuid.uuid4(), "org_id": org_id, "doc_id": doc_id},
            )

    with migration_engine.connect() as conn:
        inv_privs = (
            conn.execute(
                text(
                    "SELECT privilege_type "
                    "FROM information_schema.role_table_grants "
                    "WHERE grantee = 'billbridge_app' AND table_name = 'invoices'"
                )
            )
            .scalars()
            .all()
        )
        assert set(inv_privs) == {"SELECT", "INSERT", "UPDATE"}

        line_privs = (
            conn.execute(
                text(
                    "SELECT privilege_type "
                    "FROM information_schema.role_table_grants "
                    "WHERE grantee = 'billbridge_app' AND table_name = 'invoice_lines'"
                )
            )
            .scalars()
            .all()
        )
        assert set(line_privs) == {"SELECT", "INSERT", "UPDATE", "DELETE"}

    alembic_cfg = build_alembic_config(db_settings)
    command.downgrade(alembic_cfg, "0015_confidence_score_bounds")
    with migration_engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('public.invoice_lines')")).scalar_one() is None
        assert conn.execute(text("SELECT to_regclass('public.invoices')")).scalar_one() is None

    command.upgrade(alembic_cfg, "head")
    with migration_engine.connect() as conn:
        assert (
            conn.execute(text("SELECT to_regclass('public.invoices')")).scalar_one() == "invoices"
        )
        assert (
            conn.execute(text("SELECT to_regclass('public.invoice_lines')")).scalar_one()
            == "invoice_lines"
        )
