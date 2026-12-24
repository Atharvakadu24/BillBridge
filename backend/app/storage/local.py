from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import uuid
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from app.storage.base import (
    EmptyFileError,
    FileTooLargeError,
    StorageError,
    StoredObject,
    UnsupportedFileTypeError,
)

logger = logging.getLogger(__name__)

_CHUNK_SIZE = 65_536
_SIGNATURES: tuple[tuple[bytes, str, str], ...] = (
    (b"%PDF-", "application/pdf", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png", "png"),
    (b"\xff\xd8\xff", "image/jpeg", "jpg"),
)


def detect_document_type(leading_bytes: bytes) -> tuple[str, str]:
    """Detect allowed document MIME type and extension strictly from file signature."""
    if not leading_bytes:
        raise EmptyFileError("Uploaded file is empty.")
    for magic, mime_type, ext in _SIGNATURES:
        if leading_bytes.startswith(magic):
            return mime_type, ext
    raise UnsupportedFileTypeError("Unsupported or invalid file signature. Allowed: PDF, JPG, PNG.")


class LocalStorageBackend:
    """Local filesystem storage using temp files and atomic os.replace finalization."""

    def __init__(self, *, root_dir: Path, max_size_bytes: int) -> None:
        if max_size_bytes <= 0:
            raise ValueError("max_size_bytes must be positive.")
        self._root_dir = root_dir.resolve()
        self._max_size_bytes = max_size_bytes

    @property
    def root_dir(self) -> Path:
        return self._root_dir

    @property
    def max_size_bytes(self) -> int:
        return self._max_size_bytes

    def _resolve_key(self, storage_key: str) -> Path:
        if not storage_key or storage_key.startswith(("/", "\\")):
            raise StorageError("Invalid storage key.")
        posix_path = PurePosixPath(storage_key)
        if posix_path.is_absolute() or ".." in posix_path.parts:
            raise StorageError("Path traversal detected in storage key.")
        resolved = (self._root_dir / Path(*posix_path.parts)).resolve()
        if not resolved.is_relative_to(self._root_dir) or resolved == self._root_dir:
            raise StorageError("Resolved storage path escapes storage root.")
        return resolved

    def save_stream(
        self,
        stream: BinaryIO,
        *,
        org_id: uuid.UUID,
        client_id: uuid.UUID,
    ) -> StoredObject:
        tmp_dir = self._root_dir / ".tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)

        hasher = hashlib.sha256()
        total_bytes = 0
        detected: tuple[str, str] | None = None
        tmp_path: Path | None = None

        try:
            with tempfile.NamedTemporaryFile(dir=tmp_dir, prefix="upload_", delete=False) as tmp:
                tmp_path = Path(tmp.name)
                while True:
                    chunk = stream.read(_CHUNK_SIZE)
                    if not chunk:
                        break

                    if detected is None:
                        detected = detect_document_type(chunk)

                    total_bytes += len(chunk)
                    if total_bytes > self._max_size_bytes:
                        raise FileTooLargeError(
                            f"Uploaded file exceeds maximum allowed size of "
                            f"{self._max_size_bytes} bytes."
                        )

                    hasher.update(chunk)
                    tmp.write(chunk)

            if total_bytes == 0 or detected is None:
                raise EmptyFileError("Uploaded file is empty.")

            mime_type, ext = detected
            storage_key = f"orgs/{org_id}/clients/{client_id}/{uuid.uuid4().hex}.{ext}"
            target_path = self._resolve_key(storage_key)
            target_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp_path, target_path)
            tmp_path = None

            return StoredObject(
                storage_key=storage_key,
                size_bytes=total_bytes,
                sha256=hasher.hexdigest(),
                mime_type=mime_type,
            )
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Failed to remove temporary upload file.")

    def save_bytes(self, data: bytes, *, storage_key: str) -> int:
        target_path = self._resolve_key(storage_key)
        tmp_dir = self._root_dir / ".tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=tmp_dir, prefix="artifact_", delete=False) as tmp:
                tmp_path = Path(tmp.name)
                tmp.write(data)
            target_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp_path, target_path)
            tmp_path = None
            return len(data)
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Failed to remove temporary artifact file.")

    def open_read(self, storage_key: str) -> BinaryIO:
        target_path = self._resolve_key(storage_key)
        if not target_path.is_file():
            raise StorageError("Stored object not found.")
        return target_path.open("rb")

    def delete(self, storage_key: str) -> None:
        target_path = self._resolve_key(storage_key)
        target_path.unlink(missing_ok=True)

    def delete_safely(self, storage_key: str) -> bool:
        try:
            self.delete(storage_key)
            return True
        except (OSError, StorageError):
            logger.warning(
                "Failed to clean up orphaned storage object.",
                extra={"storage_key": storage_key},
            )
            return False

    def exists(self, storage_key: str) -> bool:
        return self._resolve_key(storage_key).is_file()
