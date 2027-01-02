from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import BinaryIO
from urllib.parse import quote

from sqlalchemy import and_, event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.clients.service import ArchivedClientError, get_client
from app.models.document import Document, ExtractionJob, OutboxEvent, UploadIdempotencyKey
from app.models.invoice import Invoice
from app.storage.base import StorageBackend


class DocumentNotFoundError(Exception):
    """Raised when an active document does not exist in the authorized organization."""


class IdempotencyConflictError(Exception):
    """Raised when an Idempotency-Key is reused with different upload content."""


class DuplicateDocumentError(Exception):
    """Raised when active content with the same SHA-256 already exists for the client."""

    def __init__(self, existing_document_id: uuid.UUID) -> None:
        super().__init__("Duplicate document already exists for this client.")
        self.existing_document_id = existing_document_id


@dataclass(frozen=True)
class UploadResult:
    """Result of document upload or idempotent replay."""

    document: Document
    job: ExtractionJob
    idempotent_replay: bool = False


def sanitize_original_filename(raw_name: str | None) -> str:
    """Sanitize a client-supplied filename for metadata storage only."""
    if not raw_name:
        return "upload"
    base = PurePosixPath(PureWindowsPath(raw_name).name).name
    cleaned = "".join(ch for ch in base if ord(ch) >= 32 and ord(ch) != 127).strip()
    if not cleaned or cleaned in {".", ".."}:
        return "upload"
    return cleaned[:255]


def _is_idempotency_conflict_error(exc: IntegrityError) -> bool:
    orig_msg = str(exc.orig).lower() if exc.orig is not None else ""
    return "uq_upload_idempotency_org_client_key" in orig_msg


def _is_duplicate_hash_error(exc: IntegrityError) -> bool:
    orig_msg = str(exc.orig).lower() if exc.orig is not None else ""
    return "uq_documents_org_client_sha256_active" in orig_msg


def upload_client_document(
    session: Session,
    storage: StorageBackend,
    *,
    org_id: uuid.UUID,
    client_id: uuid.UUID,
    uploaded_by: uuid.UUID,
    stream: BinaryIO,
    original_filename: str | None,
    idempotency_key: str | None = None,
) -> UploadResult:
    """Validate client, stream file to storage, and atomically create document, job, and outbox."""
    client = get_client(session, org_id=org_id, client_id=client_id)
    if client.archived_at is not None:
        raise ArchivedClientError("Cannot upload documents to an archived client.")

    normalized_idem_key: str | None = None
    if idempotency_key is not None:
        normalized_idem_key = idempotency_key.strip()
        if not normalized_idem_key:
            normalized_idem_key = None
        elif len(normalized_idem_key) > 128:
            raise ValueError("Idempotency-Key must be at most 128 characters.")

    safe_name = sanitize_original_filename(original_filename)
    stored = storage.save_stream(stream, org_id=org_id, client_id=client_id)

    # Ensure any subsequent DB failure or commit rollback cleans up the newly written file.
    def _cleanup_on_rollback(_sess: Session) -> None:
        storage.delete_safely(stored.storage_key)

    event.listen(session, "after_rollback", _cleanup_on_rollback, once=True)

    # 1. Request idempotency check
    if normalized_idem_key is not None:
        existing_idem = session.execute(
            select(UploadIdempotencyKey).where(
                UploadIdempotencyKey.org_id == org_id,
                UploadIdempotencyKey.client_id == client_id,
                UploadIdempotencyKey.idempotency_key == normalized_idem_key,
            )
        ).scalar_one_or_none()
        if existing_idem is not None:
            storage.delete_safely(stored.storage_key)
            if existing_idem.request_sha256 != stored.sha256:
                raise IdempotencyConflictError(
                    "Idempotency-Key has already been used with different file content."
                )
            existing_doc = session.execute(
                select(Document).where(
                    Document.org_id == org_id,
                    Document.id == existing_idem.document_id,
                )
            ).scalar_one()
            existing_job = session.execute(
                select(ExtractionJob).where(
                    ExtractionJob.org_id == org_id,
                    ExtractionJob.id == existing_idem.job_id,
                )
            ).scalar_one()
            return UploadResult(
                document=existing_doc,
                job=existing_job,
                idempotent_replay=True,
            )

    # 2. Active content duplicate check (deleted_at IS NULL)
    existing_doc = session.execute(
        select(Document).where(
            Document.org_id == org_id,
            Document.client_id == client_id,
            Document.sha256 == stored.sha256,
            Document.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
    if existing_doc is not None:
        storage.delete_safely(stored.storage_key)
        raise DuplicateDocumentError(existing_doc.id)

    # 3. Transactional creation of Document, ExtractionJob, OutboxEvent, and IdempotencyKey
    doc_id = uuid.uuid4()
    job_id = uuid.uuid4()

    document = Document(
        id=doc_id,
        org_id=org_id,
        client_id=client_id,
        uploaded_by=uploaded_by,
        storage_key=stored.storage_key,
        original_name=safe_name,
        mime_type=stored.mime_type,
        size_bytes=stored.size_bytes,
        sha256=stored.sha256,
    )
    job = ExtractionJob(
        id=job_id,
        org_id=org_id,
        document_id=doc_id,
        status="queued",
        stage="queued",
    )
    outbox = OutboxEvent(
        id=uuid.uuid4(),
        org_id=org_id,
        event_type="job.queued",
        aggregate_type="extraction_job",
        aggregate_id=job_id,
        payload={
            "org_id": str(org_id),
            "client_id": str(client_id),
            "document_id": str(doc_id),
            "job_id": str(job_id),
        },
    )
    session.add(document)
    session.add(job)
    session.add(outbox)

    if normalized_idem_key is not None:
        session.add(
            UploadIdempotencyKey(
                id=uuid.uuid4(),
                org_id=org_id,
                client_id=client_id,
                idempotency_key=normalized_idem_key,
                request_sha256=stored.sha256,
                document_id=doc_id,
                job_id=job_id,
            )
        )

    try:
        session.flush()
    except IntegrityError as exc:
        storage.delete_safely(stored.storage_key)
        if _is_idempotency_conflict_error(exc):
            raise IdempotencyConflictError(
                "Idempotency-Key conflict under concurrent upload."
            ) from exc
        if _is_duplicate_hash_error(exc):
            concurrent_doc = session.execute(
                select(Document).where(
                    Document.org_id == org_id,
                    Document.client_id == client_id,
                    Document.sha256 == stored.sha256,
                    Document.deleted_at.is_(None),
                )
            ).scalar_one_or_none()
            if concurrent_doc is not None:
                raise DuplicateDocumentError(concurrent_doc.id) from exc
        raise

    return UploadResult(document=document, job=job, idempotent_replay=False)


_PATH_LIKE_RE = re.compile(r"(?:[A-Za-z]:\\|/(?:tmp|var|home|Users|app|orgs)/)\S+")


def sanitize_job_error(raw: str | None) -> str | None:
    """Return a single-line sanitized job failure summary without filesystem paths."""
    if not raw:
        return None
    single_line = " ".join(raw.splitlines()).strip()
    if not single_line:
        return None
    redacted = _PATH_LIKE_RE.sub("[redacted-path]", single_line)
    if len(redacted) > 300:
        return f"{redacted[:297]}..."
    return redacted


def build_content_disposition(original_name: str) -> str:
    """Build a safe inline Content-Disposition header value for the original filename."""
    cleaned = sanitize_original_filename(original_name)
    ascii_fallback = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in {'"', "\\", ";"} else "_" for ch in cleaned
    ).strip()
    if not ascii_fallback:
        ascii_fallback = "document"
    encoded = quote(cleaned, safe="")
    return f"inline; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


@dataclass(frozen=True)
class DocumentReadRecord:
    """Combined active document, latest extraction job, and optional invoice ID."""

    document: Document
    job: ExtractionJob | None
    invoice_id: uuid.UUID | None


def _latest_job_subquery(org_id: uuid.UUID):
    ranked = (
        select(
            ExtractionJob.id.label("job_id"),
            ExtractionJob.document_id.label("document_id"),
            func.row_number()
            .over(
                partition_by=ExtractionJob.document_id,
                order_by=(ExtractionJob.created_at.desc(), ExtractionJob.id.desc()),
            )
            .label("rn"),
        )
        .where(ExtractionJob.org_id == org_id)
        .subquery()
    )
    return ranked


def list_documents(
    session: Session,
    *,
    org_id: uuid.UUID,
    client_id: uuid.UUID | None = None,
    job_status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[DocumentReadRecord]:
    """List active documents in `org_id` with latest job and linked invoice ID."""
    ranked_jobs = _latest_job_subquery(org_id)

    stmt = (
        select(Document, ExtractionJob, Invoice.id)
        .outerjoin(
            ranked_jobs,
            and_(
                ranked_jobs.c.document_id == Document.id,
                ranked_jobs.c.rn == 1,
            ),
        )
        .outerjoin(
            ExtractionJob,
            and_(
                ExtractionJob.id == ranked_jobs.c.job_id,
                ExtractionJob.org_id == org_id,
            ),
        )
        .outerjoin(
            Invoice,
            and_(
                Invoice.org_id == Document.org_id,
                Invoice.document_id == Document.id,
            ),
        )
        .where(
            Document.org_id == org_id,
            Document.deleted_at.is_(None),
        )
    )

    if client_id is not None:
        stmt = stmt.where(Document.client_id == client_id)
    if job_status is not None:
        stmt = stmt.where(ExtractionJob.status == job_status)

    stmt = stmt.order_by(Document.created_at.desc(), Document.id.desc()).limit(limit).offset(offset)

    rows = session.execute(stmt).all()
    return [
        DocumentReadRecord(document=doc, job=job, invoice_id=invoice_id)
        for doc, job, invoice_id in rows
    ]


def get_document_detail(
    session: Session,
    *,
    org_id: uuid.UUID,
    document_id: uuid.UUID,
) -> DocumentReadRecord:
    """Retrieve a single active document with latest job and optional invoice ID."""
    ranked_jobs = _latest_job_subquery(org_id)

    row = session.execute(
        select(Document, ExtractionJob, Invoice.id)
        .outerjoin(
            ranked_jobs,
            and_(
                ranked_jobs.c.document_id == Document.id,
                ranked_jobs.c.rn == 1,
            ),
        )
        .outerjoin(
            ExtractionJob,
            and_(
                ExtractionJob.id == ranked_jobs.c.job_id,
                ExtractionJob.org_id == org_id,
            ),
        )
        .outerjoin(
            Invoice,
            and_(
                Invoice.org_id == Document.org_id,
                Invoice.document_id == Document.id,
            ),
        )
        .where(
            Document.org_id == org_id,
            Document.id == document_id,
            Document.deleted_at.is_(None),
        )
    ).first()

    if row is None:
        raise DocumentNotFoundError("Document not found.")

    doc, job, invoice_id = row
    return DocumentReadRecord(document=doc, job=job, invoice_id=invoice_id)


def get_active_document(
    session: Session,
    *,
    org_id: uuid.UUID,
    document_id: uuid.UUID,
) -> Document:
    """Retrieve an active (non-deleted) document scoped to `org_id`."""
    doc = session.execute(
        select(Document).where(
            Document.org_id == org_id,
            Document.id == document_id,
            Document.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
    if doc is None:
        raise DocumentNotFoundError("Document not found.")
    return doc
