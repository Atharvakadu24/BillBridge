from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _normalize_client_name(value: str) -> str:
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        raise ValueError("Client name must not be empty or whitespace-only.")
    if len(cleaned) > 255:
        raise ValueError("Client name must be at most 255 characters.")
    return cleaned


def _normalize_optional_gstin(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().upper()
    if not cleaned:
        return None
    if len(cleaned) > 15:
        raise ValueError("gstin must be at most 15 characters.")
    return cleaned


def _normalize_optional_state_code(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().upper()
    if not cleaned:
        return None
    if len(cleaned) != 2:
        raise ValueError("state_code must be exactly 2 characters.")
    return cleaned


class ClientCreateRequest(BaseModel):
    """Request payload for creating a client in the active organization."""

    model_config = ConfigDict(extra="forbid")

    name: str
    gstin: str | None = None
    state_code: str | None = None
    ledger_mapping: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _normalize_client_name(value)

    @field_validator("gstin")
    @classmethod
    def validate_gstin(cls, value: str | None) -> str | None:
        return _normalize_optional_gstin(value)

    @field_validator("state_code")
    @classmethod
    def validate_state_code(cls, value: str | None) -> str | None:
        return _normalize_optional_state_code(value)


class ClientUpdateRequest(BaseModel):
    """Request payload for partial updates to an active client."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    gstin: str | None = None
    state_code: str | None = None
    ledger_mapping: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("Client name cannot be null.")
        return _normalize_client_name(value)

    @field_validator("gstin")
    @classmethod
    def validate_gstin(cls, value: str | None) -> str | None:
        return _normalize_optional_gstin(value)

    @field_validator("state_code")
    @classmethod
    def validate_state_code(cls, value: str | None) -> str | None:
        return _normalize_optional_state_code(value)

    @field_validator("ledger_mapping")
    @classmethod
    def validate_ledger_mapping(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            raise ValueError("ledger_mapping cannot be null.")
        return value


class ClientResponse(BaseModel):
    """Public client representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    gstin: str | None
    state_code: str | None
    ledger_mapping: dict[str, Any]
    archived_at: datetime | None
    created_at: datetime


class ClientListResponse(BaseModel):
    """Paginated list of clients in the active organization."""

    clients: list[ClientResponse]
    limit: int
    offset: int
