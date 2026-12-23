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
