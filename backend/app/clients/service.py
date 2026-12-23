from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.client import Client


class ClientNotFoundError(Exception):
    """Raised when a client does not exist within the authorized organization."""


class DuplicateClientNameError(Exception):
    """Raised when a client name conflicts within the same organization."""


class ArchivedClientError(Exception):
    """Raised when attempting to modify or re-archive an already archived client."""


def _is_duplicate_client_name_error(exc: IntegrityError) -> bool:
    orig_msg = str(exc.orig).lower() if exc.orig is not None else ""
    return "uq_clients_org_id_lower_name" in orig_msg


def create_client(
    session: Session,
    *,
    org_id: uuid.UUID,
    name: str,
    gstin: str | None = None,
    state_code: str | None = None,
    ledger_mapping: dict[str, Any] | None = None,
) -> Client:
    """Create a client within the already-authorized `org_id` tenant context."""
    client = Client(
        id=uuid.uuid4(),
        org_id=org_id,
        name=name,
        gstin=gstin,
        state_code=state_code,
        ledger_mapping={} if ledger_mapping is None else ledger_mapping,
    )
    session.add(client)
    try:
        session.flush()
    except IntegrityError as exc:
        if _is_duplicate_client_name_error(exc):
            raise DuplicateClientNameError(
                "A client with this name already exists in this organization."
            ) from exc
        raise
    return client


def list_clients(
    session: Session,
    *,
    org_id: uuid.UUID,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[Client]:
    """List clients belonging to `org_id` (excluding archived clients by default)."""
    stmt = select(Client).where(Client.org_id == org_id)
    if not include_archived:
        stmt = stmt.where(Client.archived_at.is_(None))
    stmt = stmt.order_by(Client.created_at.asc(), Client.id.asc()).limit(limit).offset(offset)
    return list(session.execute(stmt).scalars().all())


def get_client(
    session: Session,
    *,
    org_id: uuid.UUID,
    client_id: uuid.UUID,
) -> Client:
    """Retrieve a single client scoped to `org_id`, or raise ClientNotFoundError."""
    client = session.execute(
        select(Client).where(Client.org_id == org_id, Client.id == client_id)
    ).scalar_one_or_none()
    if client is None:
        raise ClientNotFoundError("Client not found.")
    return client


def update_client(
    session: Session,
    *,
    org_id: uuid.UUID,
    client_id: uuid.UUID,
    updates: dict[str, Any],
) -> Client:
    """Apply partial updates to an active client within `org_id`."""
    client = get_client(session, org_id=org_id, client_id=client_id)
    if client.archived_at is not None:
        raise ArchivedClientError("Archived clients cannot be modified.")

    for field_name in ("name", "gstin", "state_code", "ledger_mapping"):
        if field_name in updates:
            setattr(client, field_name, updates[field_name])

    try:
        session.flush()
    except IntegrityError as exc:
        if _is_duplicate_client_name_error(exc):
            raise DuplicateClientNameError(
                "A client with this name already exists in this organization."
            ) from exc
        raise
    return client


def archive_client(
    session: Session,
    *,
    org_id: uuid.UUID,
    client_id: uuid.UUID,
) -> Client:
    """Soft-archive an active client within `org_id`."""
    client = get_client(session, org_id=org_id, client_id=client_id)
    if client.archived_at is not None:
        raise ArchivedClientError("Client is already archived.")
    client.archived_at = datetime.now(UTC)
    session.flush()
    return client
