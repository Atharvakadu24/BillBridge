from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
from sqlalchemy import event, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.confidence.routing import RoutingPolicy, evaluate_confidence_and_routing
from app.config import WorkerSettings
from app.db.session import session_scope
from app.db.tenant import set_tenant_context
from app.extraction.schemas import ExtractedInvoiceProposal
from app.grounding.schemas import DocumentGroundingResultData
from app.jobs.service import ClaimedJob, StaleJobLeaseError
from app.models.document import (
    Document,
    DocumentConfidenceResult,
    DocumentExtractionResult,
    DocumentGroundingResult,
    DocumentValidationResult,
    ExtractionJob,
)
from app.storage.base import StorageBackend
from app.validation.schemas import DocumentValidationResultData
from app.worker.handler import PermanentJobError


class ConfidenceHandler:
    """JobHandler that runs deterministic confidence scoring and invoice review routing."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        storage: StorageBackend,
        policy: RoutingPolicy | None = None,
        lease_timeout_seconds: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._policy = policy or RoutingPolicy()
        effective_timeout = (
            lease_timeout_seconds
            if lease_timeout_seconds is not None
            else WorkerSettings.from_env().lease_timeout_seconds
        )
        if effective_timeout <= 0:
            raise ValueError("lease_timeout_seconds must be positive.")
        self._lease_timeout_seconds = effective_timeout

    def handle(self, job: ClaimedJob) -> str | None:
        # 1. Short transaction: load document, extraction, grounding, and validation metadata.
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

            extract_result_id = extract.id
            extract_key = extract.structured_artifact_storage_key
            ground_result_id = ground.id
            ground_key = ground.artifact_storage_key
            valid_result_id = valid.id
            valid_key = valid.artifact_storage_key
            model_name = extract.model_name

        # 2. Load artifacts and run confidence scoring + routing outside DB transactions.
        try:
            with self._storage.open_read(extract_key) as stream:
                proposal = ExtractedInvoiceProposal.model_validate_json(stream.read())
            with self._storage.open_read(ground_key) as stream:
                grounding = DocumentGroundingResultData.model_validate_json(stream.read())
            with self._storage.open_read(valid_key) as stream:
                validation = DocumentValidationResultData.model_validate_json(stream.read())
        except ValidationError as exc:
            raise PermanentJobError(
                "Invalid extraction, grounding, or validation artifact."
            ) from exc

        confidence_data = evaluate_confidence_and_routing(
            proposal,
            grounding,
            validation,
            policy=self._policy,
        )
        artifact_bytes = confidence_data.model_dump_json().encode("utf-8")
        artifact_sha256 = hashlib.sha256(artifact_bytes).hexdigest()
        artifact_key = (
            f"orgs/{job.org_id}/confidence/{job.document_id}/{uuid.uuid4().hex[:16]}.json"
        )
        self._storage.save_bytes(artifact_bytes, storage_key=artifact_key)

        # 3. Short transaction: verify active lease under row lock before persisting.
        old_artifact_key: str | None = None
        with session_scope(self._session_factory) as session:
            set_tenant_context(session, job.org_id)

            def _cleanup_new_artifact(_sess: Session) -> None:
                self._storage.delete_safely(artifact_key)

            event.listen(session, "after_rollback", _cleanup_new_artifact, once=True)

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
                select(DocumentConfidenceResult).where(
                    DocumentConfidenceResult.org_id == job.org_id,
                    DocumentConfidenceResult.document_id == job.document_id,
                )
            ).scalar_one_or_none()
            if existing is not None:
                old_artifact_key = existing.artifact_storage_key

            now = datetime.now(UTC)
            summary = confidence_data.summary
            routing = confidence_data.routing
            upsert_stmt = pg_insert(DocumentConfidenceResult).values(
                id=uuid.uuid4(),
                org_id=job.org_id,
                document_id=job.document_id,
                extraction_result_id=extract_result_id,
                grounding_result_id=ground_result_id,
                validation_result_id=valid_result_id,
                job_id=job.id,
                schema_version=confidence_data.schema_version,
                routing_policy_version=routing.policy_version,
                extraction_schema_version=confidence_data.extraction_schema_version,
                grounding_schema_version=confidence_data.grounding_schema_version,
                validation_schema_version=confidence_data.validation_schema_version,
                routing_outcome=routing.outcome,
                auto_approval_eligible=routing.auto_approval_eligible,
                evaluated_field_count=summary.evaluated_field_count,
                missing_field_count=summary.missing_field_count,
                mean_field_score=summary.mean_field_score,
                min_field_score=summary.min_field_score,
                required_min_score=summary.required_min_score,
                attempt_number=job.attempts,
                artifact_storage_key=artifact_key,
                artifact_sha256=artifact_sha256,
                created_at=now,
                updated_at=now,
            )
            upsert_stmt = upsert_stmt.on_conflict_do_update(
                constraint="uq_doc_conf_org_doc",
                set_={
                    "extraction_result_id": extract_result_id,
                    "grounding_result_id": ground_result_id,
                    "validation_result_id": valid_result_id,
                    "job_id": job.id,
                    "schema_version": confidence_data.schema_version,
                    "routing_policy_version": routing.policy_version,
                    "extraction_schema_version": confidence_data.extraction_schema_version,
                    "grounding_schema_version": confidence_data.grounding_schema_version,
                    "validation_schema_version": confidence_data.validation_schema_version,
                    "routing_outcome": routing.outcome,
                    "auto_approval_eligible": routing.auto_approval_eligible,
                    "evaluated_field_count": summary.evaluated_field_count,
                    "missing_field_count": summary.missing_field_count,
                    "mean_field_score": summary.mean_field_score,
                    "min_field_score": summary.min_field_score,
                    "required_min_score": summary.required_min_score,
                    "attempt_number": job.attempts,
                    "artifact_storage_key": artifact_key,
                    "artifact_sha256": artifact_sha256,
                    "updated_at": now,
                },
            )
            session.execute(upsert_stmt)

        if old_artifact_key and old_artifact_key != artifact_key:
            self._storage.delete_safely(old_artifact_key)

        return model_name
