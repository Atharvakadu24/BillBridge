from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

TENANT_SETTING_NAME = "app.org_id"


def set_tenant_context(session: Session, org_id: uuid.UUID) -> None:
    """Set transaction-local PostgreSQL tenant context (`app.org_id`) safely.

    Uses `set_config(..., is_local => true)`, which is equivalent to `SET LOCAL`
    and automatically clears when the current transaction commits or rolls back.
    """
    if not isinstance(org_id, uuid.UUID):
        raise TypeError("org_id must be a uuid.UUID instance.")
    if not session.in_transaction():
        raise RuntimeError("Cannot set tenant context outside an active database transaction.")

    session.execute(
        text("SELECT set_config(:setting_name, :org_id, true)"),
        {"setting_name": TENANT_SETTING_NAME, "org_id": str(org_id)},
    )


def clear_tenant_context(session: Session) -> None:
    """Clear the transaction-local tenant context within the active transaction."""
    if not session.in_transaction():
        raise RuntimeError("Cannot clear tenant context outside an active database transaction.")

    session.execute(
        text("SELECT set_config(:setting_name, '', true)"),
        {"setting_name": TENANT_SETTING_NAME},
    )


def get_tenant_context(session: Session) -> uuid.UUID | None:
    """Return the current transaction-local tenant UUID, or None if unset/empty."""
    raw = session.execute(
        text("SELECT NULLIF(current_setting(:setting_name, true), '')"),
        {"setting_name": TENANT_SETTING_NAME},
    ).scalar_one_or_none()
    if raw is None:
        return None
    return uuid.UUID(str(raw))
