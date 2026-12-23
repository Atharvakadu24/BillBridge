from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

MembershipRole = Literal["owner", "accountant", "viewer"]

ROLE_RANK: dict[str, int] = {
    "viewer": 1,
    "accountant": 2,
    "owner": 3,
}


@dataclass(frozen=True)
class TenantContext:
    """Authorized user, verified organization membership, and active tenant DB session."""

    user_id: uuid.UUID
    email: str
    full_name: str | None
    org_id: uuid.UUID
    role: MembershipRole
    session: Session


def verify_org_membership(
    session: Session,
    *,
    user_id: uuid.UUID,
    org_id: uuid.UUID,
) -> MembershipRole | None:
    """Verify user's persisted membership in org_id without setting app.org_id first.

    Returns the verified role (`owner`, `accountant`, or `viewer`), or None if the
    organization does not exist, the user has no membership, the user is inactive,
    or the stored role is unrecognized (fail-closed).
    """
    if not isinstance(user_id, uuid.UUID):
        raise TypeError("user_id must be a uuid.UUID instance.")
    if not isinstance(org_id, uuid.UUID):
        raise TypeError("org_id must be a uuid.UUID instance.")

    role = session.execute(
        text("SELECT public.resolve_user_org_role(:user_id, :org_id)"),
        {"user_id": user_id, "org_id": org_id},
    ).scalar_one_or_none()

    if not isinstance(role, str) or role not in ROLE_RANK:
        return None
    return role  # type: ignore[return-value]


def has_minimum_role(actual_role: str, minimum_role: str) -> bool:
    """Return True iff both roles are known and actual_role >= minimum_role."""
    actual_rank = ROLE_RANK.get(actual_role)
    minimum_rank = ROLE_RANK.get(minimum_role)
    if actual_rank is None or minimum_rank is None:
        return False
    return actual_rank >= minimum_rank
