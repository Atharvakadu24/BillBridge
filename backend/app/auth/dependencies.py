from __future__ import annotations

import hmac
import uuid
from collections.abc import Callable, Iterator

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session, sessionmaker

from app.auth.authorization import (
    ROLE_RANK,
    TenantContext,
    has_minimum_role,
    verify_org_membership,
)
from app.auth.sessions import AuthenticatedSession, AuthenticatedUser, validate_session_token
from app.auth.tokens import hash_session_token
from app.config import AuthSettings
from app.db.session import session_scope
from app.db.tenant import set_tenant_context

ORG_ID_HEADER_NAME = "X-Org-Id"


def get_session_factory(request: Request) -> sessionmaker[Session]:
    """Retrieve the configured SQLAlchemy sessionmaker from application state."""
    session_factory: sessionmaker[Session] | None = getattr(
        request.app.state,
        "session_factory",
        None,
    )
    if session_factory is None:
        raise RuntimeError("Database session factory is not initialized.")
    return session_factory


def get_auth_settings(request: Request) -> AuthSettings:
    """Retrieve AuthSettings from application state or environment."""
    settings: AuthSettings | None = getattr(request.app.state, "auth_settings", None)
    if settings is None:
        settings = AuthSettings.from_env()
    return settings


def get_current_session(
    request: Request,
    session_factory: sessionmaker[Session] = Depends(get_session_factory),  # noqa: B008
    auth_settings: AuthSettings = Depends(get_auth_settings),  # noqa: B008
) -> AuthenticatedSession:
    """Validate the session cookie and return the authenticated session."""
    raw_token = request.cookies.get(auth_settings.session_cookie_name)
    authenticated = validate_session_token(session_factory, raw_token)
    if authenticated is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated.",
        )
    return authenticated


def get_current_user(
    current_session: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
) -> AuthenticatedUser:
    """Return the persisted active user from the already-validated session."""
    return current_session.user


def require_csrf(
    request: Request,
    current_session: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    auth_settings: AuthSettings = Depends(get_auth_settings),  # noqa: B008
) -> AuthenticatedSession:
    """Enforce database-backed double-submit CSRF verification for state-changing routes."""
    cookie_token = request.cookies.get(auth_settings.csrf_cookie_name)
    header_token = request.headers.get(auth_settings.csrf_header_name)

    if not cookie_token or not cookie_token.strip() or not header_token or not header_token.strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF verification failed.",
        )

    if not hmac.compare_digest(cookie_token, header_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF verification failed.",
        )

    header_hash = hash_session_token(header_token)
    if not hmac.compare_digest(header_hash, current_session.csrf_token_hash):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF verification failed.",
        )

    return current_session


def get_requested_org_id(request: Request) -> uuid.UUID:
    """Parse and validate the requested organization UUID from the X-Org-Id header."""
    raw_org_id = request.headers.get(ORG_ID_HEADER_NAME)
    if not raw_org_id or not raw_org_id.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{ORG_ID_HEADER_NAME} header is required.",
        )
    try:
        return uuid.UUID(raw_org_id.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{ORG_ID_HEADER_NAME} header must be a valid UUID.",
        ) from exc


def get_tenant_session(
    current_user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    org_id: uuid.UUID = Depends(get_requested_org_id),  # noqa: B008
    session_factory: sessionmaker[Session] = Depends(get_session_factory),  # noqa: B008
) -> Iterator[TenantContext]:
    """Authorize organization membership, then establish transaction-local tenant context."""
    with session_scope(session_factory) as session:
        role = verify_org_membership(
            session,
            user_id=current_user.user_id,
            org_id=org_id,
        )
        if role is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Organization access denied.",
            )
        set_tenant_context(session, org_id)
        yield TenantContext(
            user_id=current_user.user_id,
            email=current_user.email,
            full_name=current_user.full_name,
            org_id=org_id,
            role=role,
            session=session,
        )


def require_min_role(minimum_role: str) -> Callable[..., TenantContext]:
    """Return a dependency enforcing at least `minimum_role` in the authorized org."""
    if minimum_role not in ROLE_RANK:
        raise ValueError(f"Unsupported minimum role: {minimum_role!r}")

    def _check_role(
        tenant: TenantContext = Depends(get_tenant_session),  # noqa: B008
    ) -> TenantContext:
        if not has_minimum_role(tenant.role, minimum_role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient organization role.",
            )
        return tenant

    return _check_role
