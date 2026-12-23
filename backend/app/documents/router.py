from __future__ import annotations

import uuid

from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authorization import TenantContext
from app.auth.dependencies import require_csrf, require_min_role
from app.auth.sessions import AuthenticatedSession
from app.clients.service import ArchivedClientError, ClientNotFoundError
from app.config import StorageSettings
from app.documents.schemas import DocumentUploadResponse
from app.documents.service import (
    DuplicateDocumentError,
    IdempotencyConflictError,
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
