from __future__ import annotations

import hmac

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session, sessionmaker

from app.auth.sessions import AuthenticatedSession, validate_session_token
from app.auth.tokens import hash_session_token
from app.config import AuthSettings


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
