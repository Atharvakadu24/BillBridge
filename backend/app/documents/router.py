from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authorization import TenantContext
from app.auth.dependencies import require_csrf, require_min_role
from app.auth.sessions import AuthenticatedSession
from app.clients.service import ArchivedClientError, ClientNotFoundError
from app.config import StorageSettings
from app.documents.schemas import (
    DocumentDetailResponse,
    DocumentListResponse,
    DocumentSummaryResponse,
    DocumentUploadResponse,
)
from app.documents.service import (
    DocumentNotFoundError,
    DuplicateDocumentError,
    IdempotencyConflictError,
    build_content_disposition,
    get_active_document,
    get_document_detail,
    list_documents,
    sanitize_job_error,
    upload_client_document,
)
from app.storage.base import (
    EmptyFileError,
    FileTooLargeError,
    StorageBackend,
    StorageError,
    UnsupportedFileTypeError,
)
from app.storage.local import LocalStorageBackend

router = APIRouter(prefix="/api/v1/clients", tags=["documents"])
documents_read_router = APIRouter(prefix="/api/v1/documents", tags=["documents"])

_STREAM_CHUNK_SIZE = 65_536


def get_storage_backend(request: Request) -> StorageBackend:
    """Retrieve StorageBackend from application state or StorageSettings."""
    backend: StorageBackend | None = getattr(request.app.state, "storage_backend", None)
    if backend is None:
        settings = StorageSettings.from_env()
        backend = LocalStorageBackend(
            root_dir=settings.local_storage_root,
            max_size_bytes=settings.max_upload_size_bytes,
        )
    return backend


@router.post(
    "/{client_id}/documents",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_document(
    client_id: uuid.UUID,
    response: Response,
    file: UploadFile = File(...),  # noqa: B008
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    _csrf: AuthenticatedSession = Depends(require_csrf),  # noqa: B008
    tenant: TenantContext = Depends(require_min_role("accountant")),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_backend),  # noqa: B008
) -> DocumentUploadResponse:
    """Upload a PDF, JPG, or PNG document for a client and enqueue an extraction job."""
    try:
        result = upload_client_document(
            tenant.session,
            storage,
            org_id=tenant.org_id,
            client_id=client_id,
            uploaded_by=tenant.user_id,
            stream=file.file,
            original_filename=file.filename,
            idempotency_key=idempotency_key,
        )
    except ClientNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Client not found.",
        ) from exc
    except ArchivedClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot upload documents to an archived client.",
        ) from exc
    except EmptyFileError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        ) from exc
    except UnsupportedFileTypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Unsupported file type. Allowed formats: PDF, JPG, PNG.",
        ) from exc
    except FileTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Uploaded file exceeds maximum allowed size.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except IdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except DuplicateDocumentError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Duplicate document already exists for this client.",
                "existing_document_id": str(exc.existing_document_id),
            },
        ) from exc
    except (StorageError, SQLAlchemyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to process document upload.",
        ) from exc

    if result.idempotent_replay:
        response.status_code = status.HTTP_200_OK

    return DocumentUploadResponse(
        document_id=result.document.id,
        job_id=result.job.id,
        org_id=result.document.org_id,
        client_id=result.document.client_id,
        original_name=result.document.original_name,
        mime_type=result.document.mime_type,
        size_bytes=result.document.size_bytes,
        sha256=result.document.sha256,
        job_status=result.job.status,
        created_at=result.document.created_at,
        idempotent_replay=result.idempotent_replay,
    )


@documents_read_router.get(
    "",
    response_model=DocumentListResponse,
    status_code=status.HTTP_200_OK,
)
def list_org_documents(
    client_id: uuid.UUID | None = None,
    job_status: Literal["queued", "running", "succeeded", "failed", "dead"] | None = Query(
        default=None
    ),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    tenant: TenantContext = Depends(require_min_role("viewer")),  # noqa: B008
) -> DocumentListResponse:
    """List active documents in the authorized organization with latest job status."""
    try:
        records = list_documents(
            tenant.session,
            org_id=tenant.org_id,
            client_id=client_id,
            job_status=job_status,
            limit=limit,
            offset=offset,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list documents.",
        ) from exc

    return DocumentListResponse(
        documents=[
            DocumentSummaryResponse(
                document_id=rec.document.id,
                org_id=rec.document.org_id,
                client_id=rec.document.client_id,
                uploaded_by=rec.document.uploaded_by,
                original_name=rec.document.original_name,
                mime_type=rec.document.mime_type,
                size_bytes=rec.document.size_bytes,
                sha256=rec.document.sha256,
                page_count=rec.document.page_count,
                created_at=rec.document.created_at,
                job_id=rec.job.id if rec.job is not None else None,
                job_status=rec.job.status if rec.job is not None else None,
                job_stage=rec.job.stage if rec.job is not None else None,
                last_error=sanitize_job_error(rec.job.last_error) if rec.job is not None else None,
                invoice_id=rec.invoice_id,
            )
            for rec in records
        ],
        limit=limit,
        offset=offset,
    )


@documents_read_router.get(
    "/{document_id}",
    response_model=DocumentDetailResponse,
    status_code=status.HTTP_200_OK,
)
def get_org_document(
    document_id: uuid.UUID,
    tenant: TenantContext = Depends(require_min_role("viewer")),  # noqa: B008
) -> DocumentDetailResponse:
    """Retrieve safe metadata and latest processing status for an active document."""
    try:
        rec = get_document_detail(
            tenant.session,
            org_id=tenant.org_id,
            document_id=document_id,
        )
    except DocumentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve document.",
        ) from exc

    return DocumentDetailResponse(
        document_id=rec.document.id,
        org_id=rec.document.org_id,
        client_id=rec.document.client_id,
        uploaded_by=rec.document.uploaded_by,
        original_name=rec.document.original_name,
        mime_type=rec.document.mime_type,
        size_bytes=rec.document.size_bytes,
        sha256=rec.document.sha256,
        page_count=rec.document.page_count,
        created_at=rec.document.created_at,
        job_id=rec.job.id if rec.job is not None else None,
        job_status=rec.job.status if rec.job is not None else None,
        job_stage=rec.job.stage if rec.job is not None else None,
        attempts=rec.job.attempts if rec.job is not None else None,
        max_attempts=rec.job.max_attempts if rec.job is not None else None,
        last_error=sanitize_job_error(rec.job.last_error) if rec.job is not None else None,
        started_at=rec.job.started_at if rec.job is not None else None,
        finished_at=rec.job.finished_at if rec.job is not None else None,
        invoice_id=rec.invoice_id,
    )


@documents_read_router.get(
    "/{document_id}/file",
    status_code=status.HTTP_200_OK,
)
def stream_org_document_file(
    document_id: uuid.UUID,
    tenant: TenantContext = Depends(require_min_role("viewer")),  # noqa: B008
    storage: StorageBackend = Depends(get_storage_backend),  # noqa: B008
) -> StreamingResponse:
    """Stream the original uploaded PDF/image bytes for an active document."""
    try:
        doc = get_active_document(
            tenant.session,
            org_id=tenant.org_id,
            document_id=document_id,
        )
    except DocumentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve document.",
        ) from exc

    try:
        file_stream = storage.open_read(doc.storage_key)
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored document file is unavailable.",
        ) from exc

    def _iter_chunks() -> Iterator[bytes]:
        try:
            while True:
                chunk = file_stream.read(_STREAM_CHUNK_SIZE)
                if not chunk:
                    break
                yield chunk
        finally:
            file_stream.close()

    headers = {
        "Content-Disposition": build_content_disposition(doc.original_name),
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "Content-Length": str(doc.size_bytes),
    }

    return StreamingResponse(
        _iter_chunks(),
        media_type=doc.mime_type,
        headers=headers,
    )
