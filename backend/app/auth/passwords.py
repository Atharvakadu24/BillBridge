from __future__ import annotations

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# argon2-cffi defaults to Argon2id (Type.ID) with library-managed 16-byte random salts.
_PASSWORD_HASHER = PasswordHasher(type=Type.ID)


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id with a unique per-hash salt."""
    if not isinstance(password, str):
        raise TypeError("Password must be a string.")
    if not password or not password.strip():
        raise ValueError("Password must not be empty or whitespace-only.")
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash safely."""
    if not isinstance(password, str) or not isinstance(stored_hash, str):
        return False
    if not password or not stored_hash or not stored_hash.strip():
        return False
    try:
        return bool(_PASSWORD_HASHER.verify(stored_hash, password))
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    """Return True if a stored Argon2id hash should be upgraded to current parameters."""
    if not isinstance(stored_hash, str) or not stored_hash.strip():
        return False
    try:
        return _PASSWORD_HASHER.check_needs_rehash(stored_hash)
    except InvalidHashError:
        return False
