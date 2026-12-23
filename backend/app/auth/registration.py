from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.auth.passwords import hash_password
from app.db.session import session_scope
from app.db.tenant import set_tenant_context
from app.models.identity import Membership, Organization, User


class DuplicateEmailError(Exception):
    """Raised when registration attempts to reuse an existing email address."""


@dataclass(frozen=True)
class RegistrationResult:
    """Result of atomic user registration and first-organization bootstrap."""

    user_id: uuid.UUID
    email: str
    full_name: str | None
    organization_id: uuid.UUID
    organization_name: str
    role: str


def _is_duplicate_email_integrity_error(exc: IntegrityError) -> bool:
    orig_msg = str(exc.orig).lower() if exc.orig is not None else ""
    return "uq_users_email" in orig_msg or "users_email_key" in orig_msg


def register_user_with_organization(
    session_factory: sessionmaker[Session],
    *,
    email: str,
    password: str,
    organization_name: str,
    full_name: str | None = None,
) -> RegistrationResult:
    """Atomically register a user, create their first organization, and assign owner role.

    Uses Approach A (server-generated `org_id` + transaction-local `set_tenant_context`)
    so forced PostgreSQL RLS on `organizations` and `memberships` remains fully enforced.
    """
    password_hash = hash_password(password)
    user_id = uuid.uuid4()
    org_id = uuid.uuid4()
    owner_role = "owner"

    with session_scope(session_factory) as session:
        user = User(
            id=user_id,
            email=email,
            password_hash=password_hash,
            full_name=full_name,
        )
        session.add(user)
        try:
            session.flush()
        except IntegrityError as exc:
            if _is_duplicate_email_integrity_error(exc):
                raise DuplicateEmailError("An account with this email already exists.") from exc
            raise

        set_tenant_context(session, org_id)

        organization = Organization(
            id=org_id,
            name=organization_name,
        )
        membership = Membership(
            org_id=org_id,
            user_id=user_id,
            role=owner_role,
        )
        session.add(organization)
        session.add(membership)
        session.flush()

    return RegistrationResult(
        user_id=user_id,
        email=email,
        full_name=full_name,
        organization_id=org_id,
        organization_name=organization_name,
        role=owner_role,
    )
