from __future__ import annotations

import hashlib
import io
import uuid
from pathlib import Path

import pytest

from app.config import StorageSettings
from app.documents.service import sanitize_original_filename
from app.storage.base import (
    EmptyFileError,
    FileTooLargeError,
    StorageError,
    UnsupportedFileTypeError,
)
from app.storage.local import LocalStorageBackend

pytestmark = pytest.mark.unit


def test_storage_settings_defaults_outside_repo_and_validates_limit() -> None:
    settings = StorageSettings.from_env({})
    assert settings.max_upload_size_bytes == 10_485_760
    assert settings.local_storage_root.is_absolute()

    with pytest.raises(ValueError, match="MAX_UPLOAD_SIZE_BYTES"):
        StorageSettings.from_env({"MAX_UPLOAD_SIZE_BYTES": "0"})

    with pytest.raises(ValueError, match="MAX_UPLOAD_SIZE_BYTES"):
        StorageSettings.from_env({"MAX_UPLOAD_SIZE_BYTES": "not-an-int"})


@pytest.mark.parametrize(
    ("payload", "expected_mime", "expected_ext"),
    [
        (b"%PDF-1.4\nsynthetic pdf body", "application/pdf", "pdf"),
        (b"\xff\xd8\xff\xe0synthetic jpeg body", "image/jpeg", "jpg"),
        (b"\x89PNG\r\n\x1a\nsynthetic png body", "image/png", "png"),
    ],
)
def test_local_storage_streams_valid_signatures_and_computes_sha256(
    tmp_path: Path,
    payload: bytes,
    expected_mime: str,
    expected_ext: str,
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=1024)
    org_id = uuid.uuid4()
    client_id = uuid.uuid4()

    stored = storage.save_stream(io.BytesIO(payload), org_id=org_id, client_id=client_id)

    assert stored.mime_type == expected_mime
    assert stored.size_bytes == len(payload)
    assert stored.sha256 == hashlib.sha256(payload).hexdigest()
    assert stored.storage_key.startswith(f"orgs/{org_id}/clients/{client_id}/")
    assert stored.storage_key.endswith(f".{expected_ext}")
    assert storage.exists(stored.storage_key) is True
    assert list((tmp_path / ".tmp").iterdir()) == []


def test_local_storage_rejects_empty_unsupported_and_oversized_without_temp_leaks(
    tmp_path: Path,
) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=32)
    org_id = uuid.uuid4()
    client_id = uuid.uuid4()

    with pytest.raises(EmptyFileError):
        storage.save_stream(io.BytesIO(b""), org_id=org_id, client_id=client_id)

    with pytest.raises(UnsupportedFileTypeError):
        storage.save_stream(
            io.BytesIO(b"<html>not a pdf</html>"),
            org_id=org_id,
            client_id=client_id,
        )

    with pytest.raises(FileTooLargeError):
        storage.save_stream(
            io.BytesIO(b"%PDF-1.4\n" + b"x" * 64),
            org_id=org_id,
            client_id=client_id,
        )

    assert list((tmp_path / ".tmp").iterdir()) == []


def test_local_storage_blocks_path_traversal(tmp_path: Path) -> None:
    storage = LocalStorageBackend(root_dir=tmp_path, max_size_bytes=1024)

    for bad_key in ("", "../outside.pdf", "orgs/../../outside.pdf", "/etc/passwd", "\\abs\\file"):
        with pytest.raises(StorageError):
            storage.exists(bad_key)


def test_sanitize_original_filename_strips_paths_and_control_chars() -> None:
    assert sanitize_original_filename("../../etc/passwd") == "passwd"
    assert sanitize_original_filename("C:\\Users\\secret\\inv\x00oice.pdf") == "invoice.pdf"
    assert sanitize_original_filename(None) == "upload"
    assert sanitize_original_filename("..") == "upload"
    assert sanitize_original_filename("   ") == "upload"
