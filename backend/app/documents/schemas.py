from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel


class DocumentUploadResponse(BaseModel):
    """Safe public metadata returned after document upload (no storage paths exposed)."""

    document_id: uuid.UUID
    job_id: uuid.UUID
    org_id: uuid.UUID
    client_id: uuid.UUID
    original_name: str
    mime_type: str
    size_bytes: int
    sha256: str
    job_status: str
    created_at: datetime
    idempotent_replay: bool = False


class DocumentSummaryResponse(BaseModel):
    """Safe public summary for tenant-scoped document listing."""

    document_id: uuid.UUID
    org_id: uuid.UUID
    client_id: uuid.UUID
    uploaded_by: uuid.UUID
    original_name: str
    mime_type: str
    size_bytes: int
    sha256: str
    page_count: int | None
    created_at: datetime
    job_id: uuid.UUID | None
    job_status: str | None
    job_stage: str | None
    last_error: str | None
    invoice_id: uuid.UUID | None


class DocumentListResponse(BaseModel):
    """Paginated list of documents in the current organization."""

    documents: list[DocumentSummaryResponse]
    limit: int
    offset: int


class DocumentDetailResponse(BaseModel):
    """Safe public detail for a single active document in the organization."""

    document_id: uuid.UUID
    org_id: uuid.UUID
    client_id: uuid.UUID
    uploaded_by: uuid.UUID
    original_name: str
    mime_type: str
    size_bytes: int
    sha256: str
    page_count: int | None
    created_at: datetime
    job_id: uuid.UUID | None
    job_status: str | None
    job_stage: str | None
    attempts: int | None
    max_attempts: int | None
    last_error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    invoice_id: uuid.UUID | None
