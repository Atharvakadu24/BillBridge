from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.auth.authorization import ROLE_RANK
from app.db.session import session_scope
from app.organizations.schemas import OrganizationMembershipItem


def list_user_organizations(
    session_factory: sessionmaker[Session],
    *,
    user_id: uuid.UUID,
) -> list[OrganizationMembershipItem]:
    """Return organizations for `user_id` without establishing tenant context."""
    if not isinstance(user_id, uuid.UUID):
        raise TypeError("user_id must be a uuid.UUID instance.")

    with session_scope(session_factory) as session:
        rows = session.execute(
            text("SELECT org_id, org_name, role FROM public.list_user_organizations(:user_id)"),
            {"user_id": user_id},
        ).all()

    items: list[OrganizationMembershipItem] = []
    for row in rows:
        if not isinstance(row.role, str) or row.role not in ROLE_RANK:
            continue
        items.append(
            OrganizationMembershipItem(
                org_id=row.org_id,
                name=row.org_name,
                role=row.role,  # type: ignore[arg-type]
            )
        )
    return items
