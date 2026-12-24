from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import event, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.config import PreprocessingSettings, WorkerSettings
from app.db.session import session_scope
from app.db.tenant import set_tenant_context
from app.jobs.service import ClaimedJob, StaleJobLeaseError
from app.models.document import Document, DocumentPreprocessingResult, ExtractionJob
from app.preprocessing.ocr import OcrEngine, TesseractOcrEngine
from app.preprocessing.pipeline import preprocess_document
from app.preprocessing.schemas import (
    PermanentPreprocessingError,
    TransientPreprocessingError,
)
from app.storage.base import StorageBackend
from app.worker.handler import PermanentJobError, TransientJobError


class PreprocessingHandler:
    """JobHandler that preprocesses uploaded documents and persists normalized artifacts."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        storage: StorageBackend,
        settings: PreprocessingSettings,
        lease_timeout_seconds: int | None = None,
        ocr_engine: OcrEngine | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._settings = settings
        effective_timeout = (
            lease_timeout_seconds
            if lease_timeout_seconds is not None
            else WorkerSettings.from_env().lease_timeout_seconds
        )
        if effective_timeout <= 0:
            raise ValueError("lease_timeout_seconds must be positive.")
        self._lease_timeout_seconds = effective_timeout
        self._ocr_engine: OcrEngine = ocr_engine or TesseractOcrEngine(
            tesseract_cmd=settings.tesseract_cmd,
            lang=settings.tesseract_lang,
        )

    def handle(self, job: ClaimedJob) -> str | None:
        # 1. Short transaction: load document metadata within tenant context.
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
            client_id = doc.client_id
            storage_key = doc.storage_key
            mime_type = doc.mime_type

        # 2. Heavy I/O and CPU work strictly outside any DB transaction/connection.
        with self._storage.open_read(storage_key) as stream:
            raw_bytes = stream.read()

        try:
            result = preprocess_document(
                raw_bytes,
                document_id=job.document_id,
                mime_type=mime_type,
                settings=self._settings,
                ocr_engine=self._ocr_engine,
            )
        except PermanentPreprocessingError as exc:
            raise PermanentJobError(str(exc)) from exc
        except TransientPreprocessingError as exc:
            raise TransientJobError(str(exc)) from exc

        artifact_bytes = result.model_dump_json().encode("utf-8")
        artifact_sha256 = hashlib.sha256(artifact_bytes).hexdigest()
        artifact_key = (
            f"orgs/{job.org_id}/clients/{client_id}/artifacts/"
            f"{job.document_id}/{uuid.uuid4().hex}.json"
        )
        artifact_size = self._storage.save_bytes(artifact_bytes, storage_key=artifact_key)

        # 3. Short transaction: verify active lease under row lock before any writes.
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

            # Evaluate wall-clock time after acquiring the row lock (now() freezes at BEGIN).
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
                select(DocumentPreprocessingResult).where(
                    DocumentPreprocessingResult.org_id == job.org_id,
                    DocumentPreprocessingResult.document_id == job.document_id,
                )
            ).scalar_one_or_none()
            if existing is not None:
                old_artifact_key = existing.artifact_storage_key

            now = datetime.now(UTC)
            upsert_stmt = pg_insert(DocumentPreprocessingResult).values(
                id=uuid.uuid4(),
                org_id=job.org_id,
                document_id=job.document_id,
                schema_version=result.schema_version,
                processing_path=result.processing_path,
                page_count=result.page_count,
                artifact_storage_key=artifact_key,
                artifact_sha256=artifact_sha256,
                artifact_size_bytes=artifact_size,
                warnings=result.warnings,
                created_at=now,
                updated_at=now,
            )
            upsert_stmt = upsert_stmt.on_conflict_do_update(
                constraint="uq_doc_preproc_org_doc",
                set_={
                    "schema_version": result.schema_version,
                    "processing_path": result.processing_path,
                    "page_count": result.page_count,
                    "artifact_storage_key": artifact_key,
                    "artifact_sha256": artifact_sha256,
                    "artifact_size_bytes": artifact_size,
                    "warnings": result.warnings,
                    "updated_at": now,
                },
            )
            session.execute(upsert_stmt)

            session.execute(
                update(Document)
                .where(Document.org_id == job.org_id, Document.id == job.document_id)
                .values(page_count=result.page_count)
            )

        if old_artifact_key and old_artifact_key != artifact_key:
            self._storage.delete_safely(old_artifact_key)

        return None
