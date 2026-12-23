from __future__ import annotations

import re
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

_EMAIL_RE = re.compile(r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$")
_MIN_PASSWORD_LENGTH = 8
_MAX_PASSWORD_LENGTH = 128


def normalize_and_validate_email(value: str) -> str:
    """Normalize and validate an email address consistently with CITEXT uniqueness."""
    normalized = value.strip().lower()
    if not normalized or len(normalized) > 254:
        raise ValueError("Invalid email address.")
    local_part, _, domain_part = normalized.partition("@")
    if not local_part or len(local_part) > 64 or not domain_part:
        raise ValueError("Invalid email address.")
    if not _EMAIL_RE.match(normalized):
        raise ValueError("Invalid email address.")
    if any(
        label == "" or label.startswith("-") or label.endswith("-")
        for label in domain_part.split(".")
    ):
        raise ValueError("Invalid email address.")
    return normalized


class RegisterRequest(BaseModel):
    """Request payload for user registration and initial organization bootstrap."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=254)
    password: str = Field(min_length=_MIN_PASSWORD_LENGTH, max_length=_MAX_PASSWORD_LENGTH)
    organization_name: str = Field(min_length=1, max_length=255)
    full_name: str | None = Field(default=None, max_length=255)

    @field_validator("email")
    @classmethod
    def validate_and_normalize_email(cls, value: str) -> str:
        return normalize_and_validate_email(value)

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        # Preserve exact password characters (no trimming); reject all-whitespace passwords.
        if not value.strip():
            raise ValueError("Password must not be whitespace-only.")
        return value

    @field_validator("organization_name")
    @classmethod
    def validate_organization_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Organization name must not be empty or whitespace-only.")
        return cleaned

    @field_validator("full_name")
    @classmethod
    def normalize_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class RegisterResponse(BaseModel):
    """Safe public response returned after successful registration."""

    user_id: uuid.UUID
    email: str
    full_name: str | None
    organization_id: uuid.UUID
    organization_name: str
    role: str


class LoginRequest(BaseModel):
    """Request payload for email/password authentication."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=_MAX_PASSWORD_LENGTH)

    @field_validator("email")
    @classmethod
    def validate_and_normalize_email(cls, value: str) -> str:
        return normalize_and_validate_email(value)


class LoginResponse(BaseModel):
    """Safe public response returned after login (tokens are delivered via cookies)."""

    user_id: uuid.UUID
    email: str
    full_name: str | None


class LogoutResponse(BaseModel):
    """Response returned after session revocation and cookie clearing."""

    status: str
