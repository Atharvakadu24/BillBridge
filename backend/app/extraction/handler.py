from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import event, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.config import WorkerSettings
from app.db.session import session_scope
from app.db.tenant import set_tenant_context
from app.extraction.provider import (
    ExtractionProvider,
    ExtractionRequest,
    PermanentExtractionError,
    TransientExtractionError,
)
from app.jobs.service import ClaimedJob, StaleJobLeaseError
from app.models.document import (
    Document,
    DocumentExtractionResult,
    DocumentPreprocessingResult,
    ExtractionJob,
)
from app.preprocessing.schemas import PreprocessedDocument
from app.storage.base import StorageBackend
from app.worker.handler import PermanentJobError, TransientJobError


class ExtractionHandler:
    """JobHandler that runs structured invoice extraction from preprocessing artifacts."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        storage: StorageBackend,
        provider: ExtractionProvider,
        lease_timeout_seconds: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._provider = provider
        effective_timeout = (
            lease_timeout_seconds
            if lease_timeout_seconds is not None
            else WorkerSettings.from_env().lease_timeout_seconds
        )
        if effective_timeout <= 0:
            raise ValueError("lease_timeout_seconds must be positive.")
        self._lease_timeout_seconds = effective_timeout

    def handle(self, job: ClaimedJob) -> str | None:
        # 1. Short transaction: load Document and DocumentPreprocessingResult metadata.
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

            preproc = session.execute(
                select(DocumentPreprocessingResult).where(
                    DocumentPreprocessingResult.org_id == job.org_id,
                    DocumentPreprocessingResult.document_id == job.document_id,
                )
            ).scalar_one_or_none()
            if preproc is None:
                raise PermanentJobError("Preprocessing result missing for document.")

            mime_type = doc.mime_type
            preproc_key = preproc.artifact_storage_key

        # 2. Load preprocessing artifact and invoke provider strictly outside DB transactions.
        with self._storage.open_read(preproc_key) as stream:
            preprocessed = PreprocessedDocument.model_validate_json(stream.read())

        request = ExtractionRequest(
            document_id=job.document_id,
            org_id=job.org_id,
            mime_type=mime_type,
            preprocessed=preprocessed,
        )
        try:
            response = self._provider.extract(request)
        except PermanentExtractionError as exc:
            raise PermanentJobError(str(exc)) from exc
        except TransientExtractionError as exc:
            raise TransientJobError(str(exc)) from exc

        raw_bytes = response.raw_response_text.encode("utf-8")
        raw_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        raw_key = (
            f"orgs/{job.org_id}/extractions/{job.document_id}/raw_{uuid.uuid4().hex[:16]}.json"
        )

        structured_bytes = response.proposal.model_dump_json().encode("utf-8")
        structured_sha256 = hashlib.sha256(structured_bytes).hexdigest()
        structured_key = (
            f"orgs/{job.org_id}/extractions/{job.document_id}/"
            f"structured_{uuid.uuid4().hex[:16]}.json"
        )

        self._storage.save_bytes(raw_bytes, storage_key=raw_key)
        try:
            self._storage.save_bytes(structured_bytes, storage_key=structured_key)
        except Exception:
            self._storage.delete_safely(raw_key)
            raise

        # 3. Short transaction: verify active lease under row lock before persisting.
        old_raw_key: str | None = None
        old_structured_key: str | None = None
        with session_scope(self._session_factory) as session:
            set_tenant_context(session, job.org_id)

            def _cleanup_new_artifacts(_sess: Session) -> None:
                self._storage.delete_safely(raw_key)
                self._storage.delete_safely(structured_key)

            event.listen(session, "after_rollback", _cleanup_new_artifacts, once=True)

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
                select(DocumentExtractionResult).where(
                    DocumentExtractionResult.org_id == job.org_id,
                    DocumentExtractionResult.document_id == job.document_id,
                )
            ).scalar_one_or_none()
            if existing is not None:
                old_raw_key = existing.raw_artifact_storage_key
                old_structured_key = existing.structured_artifact_storage_key

            now = datetime.now(UTC)
            upsert_stmt = pg_insert(DocumentExtractionResult).values(
                id=uuid.uuid4(),
                org_id=job.org_id,
                document_id=job.document_id,
                job_id=job.id,
                schema_version=response.proposal.schema_version,
                provider_name=response.provider_name,
                model_name=response.model_name,
                status="succeeded",
                attempt_number=job.attempts,
                raw_artifact_storage_key=raw_key,
                raw_artifact_sha256=raw_sha256,
                structured_artifact_storage_key=structured_key,
                structured_artifact_sha256=structured_sha256,
                created_at=now,
                updated_at=now,
            )
            upsert_stmt = upsert_stmt.on_conflict_do_update(
                constraint="uq_doc_extract_org_doc",
                set_={
                    "job_id": job.id,
                    "schema_version": response.proposal.schema_version,
                    "provider_name": response.provider_name,
                    "model_name": response.model_name,
                    "status": "succeeded",
                    "attempt_number": job.attempts,
                    "raw_artifact_storage_key": raw_key,
                    "raw_artifact_sha256": raw_sha256,
                    "structured_artifact_storage_key": structured_key,
                    "structured_artifact_sha256": structured_sha256,
                    "updated_at": now,
                },
            )
            session.execute(upsert_stmt)

        if old_raw_key and old_raw_key != raw_key:
            self._storage.delete_safely(old_raw_key)
        if old_structured_key and old_structured_key != structured_key:
            self._storage.delete_safely(old_structured_key)

        return response.model_name
