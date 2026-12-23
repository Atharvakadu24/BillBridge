from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, field

# 32 bytes = 256 bits of CSPRNG entropy.
SESSION_TOKEN_BYTES = 32


@dataclass(frozen=True)
class IssuedSessionToken:
    """Pair of a newly generated raw session token and its SHA-256 storage digest."""

    raw_token: str = field(repr=False)
    token_hash: str = field(repr=False)


def generate_session_token() -> str:
    """Generate a cryptographically secure, URL-safe session token (>= 256 bits)."""
    return secrets.token_urlsafe(SESSION_TOKEN_BYTES)


def hash_session_token(raw_token: str) -> str:
    """Hash a raw session token with SHA-256 for database storage."""
    if not isinstance(raw_token, str):
        raise TypeError("Session token must be a string.")
    if not raw_token or not raw_token.strip():
        raise ValueError("Session token must not be empty or whitespace-only.")
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def issue_session_token() -> IssuedSessionToken:
    """Generate a fresh session token and its SHA-256 hash."""
    raw_token = generate_session_token()
    return IssuedSessionToken(
        raw_token=raw_token,
        token_hash=hash_session_token(raw_token),
    )
