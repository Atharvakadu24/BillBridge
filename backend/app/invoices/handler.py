from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.config import WorkerSettings
from app.db.session import session_scope
from app.db.tenant import set_tenant_context
from app.extraction.schemas import ExtractedInvoiceProposal
from app.invoices.money import decimal_to_paise, initial_invoice_status_from_routing
from app.jobs.service import ClaimedJob, StaleJobLeaseError
from app.models.document import (
    Document,
    DocumentConfidenceResult,
    DocumentExtractionResult,
    DocumentGroundingResult,
    DocumentValidationResult,
    ExtractionJob,
)
from app.models.invoice import Invoice, InvoiceLine
from app.storage.base import StorageBackend
from app.worker.handler import PermanentJobError


class InvoiceMaterializationHandler:
    """JobHandler that materializes canonical Invoice and InvoiceLine rows from pipeline outputs."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        storage: StorageBackend,
        lease_timeout_seconds: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        effective_timeout = (
            lease_timeout_seconds
            if lease_timeout_seconds is not None
            else WorkerSettings.from_env().lease_timeout_seconds
        )
        if effective_timeout <= 0:
            raise ValueError("lease_timeout_seconds must be positive.")
        self._lease_timeout_seconds = effective_timeout

    def handle(self, job: ClaimedJob) -> str | None:
        # 1. Short transaction: load document and completed upstream pipeline metadata.
        with session_scope(self._session_factory) as session:
            set_tenant_context(session, job.org_id)
            doc = session.execute(
                select(Document).where(
                    Document.org_id == job.org_id,
                    Document.id == job.document_id,
                )
            ).scalar_one_or_none()
            if doc is None or doc.deleted_at is not None:
                raise PermanentJobError("Document not found or deleted.")

            extract = session.execute(
                select(DocumentExtractionResult).where(
                    DocumentExtractionResult.org_id == job.org_id,
                    DocumentExtractionResult.document_id == job.document_id,
                )
            ).scalar_one_or_none()
            if extract is None:
                raise PermanentJobError("Extraction result missing for document.")

            ground = session.execute(
                select(DocumentGroundingResult).where(
                    DocumentGroundingResult.org_id == job.org_id,
                    DocumentGroundingResult.document_id == job.document_id,
                )
            ).scalar_one_or_none()
            if ground is None:
                raise PermanentJobError("Grounding result missing for document.")

            valid = session.execute(
                select(DocumentValidationResult).where(
                    DocumentValidationResult.org_id == job.org_id,
                    DocumentValidationResult.document_id == job.document_id,
                )
            ).scalar_one_or_none()
            if valid is None:
                raise PermanentJobError("Validation result missing for document.")

            conf = session.execute(
                select(DocumentConfidenceResult).where(
                    DocumentConfidenceResult.org_id == job.org_id,
                    DocumentConfidenceResult.document_id == job.document_id,
                )
            ).scalar_one_or_none()
            if conf is None:
                raise PermanentJobError("Confidence result missing for document.")

            client_id = doc.client_id
            extract_id = extract.id
            extract_key = extract.structured_artifact_storage_key
            model_name = extract.model_name
            ground_id = ground.id
            valid_id = valid.id
            validation_status = valid.overall_status
            conf_id = conf.id
            routing_outcome = conf.routing_outcome

        # 2. Load extraction proposal outside DB transactions without mutating it.
        try:
            with self._storage.open_read(extract_key) as stream:
                proposal = ExtractedInvoiceProposal.model_validate_json(stream.read())
        except ValidationError as exc:
            raise PermanentJobError("Invalid extraction structured artifact.") from exc

        initial_status = initial_invoice_status_from_routing(routing_outcome)
        header = proposal.header
        totals = proposal.totals

        # 3. Short transaction: verify lease under row lock and upsert canonical invoice + lines.
        with session_scope(self._session_factory) as session:
            set_tenant_context(session, job.org_id)

            locked_job = session.execute(
                select(ExtractionJob)
                .where(
                    ExtractionJob.id == job.id,
                    ExtractionJob.org_id == job.org_id,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if locked_job is None:
                raise StaleJobLeaseError("Job lease is no longer active for this worker.")

            db_now = session.execute(select(func.clock_timestamp())).scalar_one()
            lease_cutoff = db_now - timedelta(seconds=self._lease_timeout_seconds)
            if (
                locked_job.status != "running"
                or locked_job.locked_by != job.locked_by
                or locked_job.locked_at is None
                or locked_job.locked_at <= lease_cutoff
            ):
                raise StaleJobLeaseError(
                    "Job lease is expired or no longer active for this worker."
                )

            existing = session.execute(
                select(Invoice)
                .where(
                    Invoice.org_id == job.org_id,
                    Invoice.document_id == job.document_id,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if existing is not None:
                if existing.status in {"approved", "rejected"}:
                    raise PermanentJobError(
                        f"Cannot overwrite finalized invoice in status {existing.status!r}."
                    )
                if existing.version > 1:
                    raise PermanentJobError(
                        "Cannot overwrite an invoice that has been manually modified."
                    )
                if (
                    existing.extraction_result_id == extract_id
                    and existing.grounding_result_id == ground_id
                    and existing.validation_result_id == valid_id
                    and existing.confidence_result_id == conf_id
                ):
                    return model_name

            now = datetime.now(UTC)
            invoice_id = existing.id if existing is not None else uuid.uuid4()
            upsert_stmt = pg_insert(Invoice).values(
                id=invoice_id,
                org_id=job.org_id,
                client_id=client_id,
                document_id=job.document_id,
                extraction_result_id=extract_id,
                grounding_result_id=ground_id,
                validation_result_id=valid_id,
                confidence_result_id=conf_id,
                status=initial_status,
                version=1,
                routing_outcome=routing_outcome,
                validation_status=validation_status,
                approved_by=None,
                approved_at=None,
                supplier_name=header.supplier_name,
                supplier_gstin=header.supplier_gstin,
                buyer_name=header.buyer_name,
                buyer_gstin=header.buyer_gstin,
                invoice_number=header.invoice_number,
                invoice_date=header.invoice_date,
                place_of_supply=header.place_of_supply,
                taxable_total_paise=decimal_to_paise(totals.taxable_total),
                cgst_total_paise=decimal_to_paise(totals.cgst_total),
                sgst_total_paise=decimal_to_paise(totals.sgst_total),
                igst_total_paise=decimal_to_paise(totals.igst_total),
                cess_total_paise=decimal_to_paise(totals.cess_total),
                round_off_paise=decimal_to_paise(totals.round_off),
                grand_total_paise=decimal_to_paise(totals.grand_total),
                currency=totals.currency,
                created_at=now,
                updated_at=now,
            )
            upsert_stmt = upsert_stmt.on_conflict_do_update(
                constraint="uq_invoices_org_doc",
                set_={
                    "extraction_result_id": extract_id,
                    "grounding_result_id": ground_id,
                    "validation_result_id": valid_id,
                    "confidence_result_id": conf_id,
                    "status": initial_status,
                    "version": Invoice.version + 1,
                    "routing_outcome": routing_outcome,
                    "validation_status": validation_status,
                    "supplier_name": header.supplier_name,
                    "supplier_gstin": header.supplier_gstin,
                    "buyer_name": header.buyer_name,
                    "buyer_gstin": header.buyer_gstin,
                    "invoice_number": header.invoice_number,
                    "invoice_date": header.invoice_date,
                    "place_of_supply": header.place_of_supply,
                    "taxable_total_paise": decimal_to_paise(totals.taxable_total),
                    "cgst_total_paise": decimal_to_paise(totals.cgst_total),
                    "sgst_total_paise": decimal_to_paise(totals.sgst_total),
                    "igst_total_paise": decimal_to_paise(totals.igst_total),
                    "cess_total_paise": decimal_to_paise(totals.cess_total),
                    "round_off_paise": decimal_to_paise(totals.round_off),
                    "grand_total_paise": decimal_to_paise(totals.grand_total),
                    "currency": totals.currency,
                    "updated_at": now,
                },
            )
            session.execute(upsert_stmt)

            session.execute(
                delete(InvoiceLine).where(
                    InvoiceLine.org_id == job.org_id,
                    InvoiceLine.invoice_id == invoice_id,
                )
            )
            for idx, item in enumerate(proposal.line_items, start=1):
                session.add(
                    InvoiceLine(
                        id=uuid.uuid4(),
                        org_id=job.org_id,
                        invoice_id=invoice_id,
                        line_number=idx,
                        description=item.description,
                        hsn_sac_code=item.hsn_sac_code,
                        quantity=item.quantity,
                        unit=item.unit,
                        rate_paise=decimal_to_paise(item.rate),
                        taxable_value_paise=decimal_to_paise(item.taxable_value),
                        tax_rate=item.tax_rate,
                        cgst_amount_paise=decimal_to_paise(item.cgst_amount),
                        sgst_amount_paise=decimal_to_paise(item.sgst_amount),
                        igst_amount_paise=decimal_to_paise(item.igst_amount),
                        cess_amount_paise=decimal_to_paise(item.cess_amount),
                        created_at=now,
                    )
                )

        return model_name
