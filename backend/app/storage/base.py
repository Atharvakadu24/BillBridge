from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import BinaryIO, Protocol


class StorageError(Exception):
    """Base error for storage operations."""


class EmptyFileError(StorageError):
    """Raised when an uploaded file has zero bytes."""


class FileTooLargeError(StorageError):
    """Raised when an uploaded file exceeds the configured size limit."""


class UnsupportedFileTypeError(StorageError):
    """Raised when an uploaded file's signature is not an allowed document type."""


@dataclass(frozen=True)
class StoredObject:
    """Metadata returned after streaming and finalizing an object in storage."""

    storage_key: str
    size_bytes: int
    sha256: str
    mime_type: str


class StorageBackend(Protocol):
    """Provider-agnostic storage interface for uploaded documents."""

    def save_stream(
        self,
        stream: BinaryIO,
        *,
        org_id: uuid.UUID,
        client_id: uuid.UUID,
    ) -> StoredObject:
        """Stream bytes to storage, validate signature/size, and compute SHA-256."""

    def save_bytes(self, data: bytes, *, storage_key: str) -> int:
        """Atomically persist bytes to an explicit storage key and return byte count."""

    def open_read(self, storage_key: str) -> BinaryIO:
        """Open a stored object for binary reading."""

    def delete(self, storage_key: str) -> None:
        """Delete a stored object by storage key."""

    def delete_safely(self, storage_key: str) -> bool:
        """Attempt deletion without raising, logging failures for observability."""

    def exists(self, storage_key: str) -> bool:
        """Return True if an object exists for storage_key."""
