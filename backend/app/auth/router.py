from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.auth.dependencies import (
    get_auth_settings,
    get_session_factory,
    require_csrf,
)
from app.auth.registration import DuplicateEmailError, register_user_with_organization
from app.auth.schemas import (
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    RegisterRequest,
    RegisterResponse,
)
from app.auth.sessions import (
    AuthenticatedSession,
    InvalidCredentialsError,
    authenticate_and_create_session,
    revoke_session,
)
from app.config import AuthSettings

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _set_auth_cookies(
    response: Response,
    *,
    auth_settings: AuthSettings,
    raw_session_token: str,
    raw_csrf_token: str,
) -> None:
    response.set_cookie(
        key=auth_settings.session_cookie_name,
        value=raw_session_token,
        max_age=auth_settings.session_ttl_seconds,
        expires=auth_settings.session_ttl_seconds,
        path=auth_settings.cookie_path,
        httponly=True,
        secure=auth_settings.cookie_secure,
        samesite=auth_settings.cookie_samesite,
    )
    response.set_cookie(
        key=auth_settings.csrf_cookie_name,
        value=raw_csrf_token,
        max_age=auth_settings.session_ttl_seconds,
        expires=auth_settings.session_ttl_seconds,
        path=auth_settings.cookie_path,
        httponly=False,
        secure=auth_settings.cookie_secure,
        samesite=auth_settings.cookie_samesite,
    )


def _clear_auth_cookies(response: Response, *, auth_settings: AuthSettings) -> None:
    response.delete_cookie(
        key=auth_settings.session_cookie_name,
        path=auth_settings.cookie_path,
        httponly=True,
        secure=auth_settings.cookie_secure,
        samesite=auth_settings.cookie_samesite,
    )
    response.delete_cookie(
        key=auth_settings.csrf_cookie_name,
        path=auth_settings.cookie_path,
        httponly=False,
        secure=auth_settings.cookie_secure,
        samesite=auth_settings.cookie_samesite,
    )


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    payload: RegisterRequest,
    session_factory: sessionmaker[Session] = Depends(get_session_factory),  # noqa: B008
) -> RegisterResponse:
    """Register a new user and bootstrap their first organization as owner."""
    try:
        result = register_user_with_organization(
            session_factory,
            email=payload.email,
            password=payload.password,
            organization_name=payload.organization_name,
            full_name=payload.full_name,
        )
    except DuplicateEmailError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Registration failed due to an internal error.",
        ) from exc

    return RegisterResponse(
        user_id=result.user_id,
        email=result.email,
        full_name=result.full_name,
        organization_id=result.organization_id,
        organization_name=result.organization_name,
        role=result.role,
    )


@router.post(
    "/login",
    response_model=LoginResponse,
    status_code=status.HTTP_200_OK,
)
def login(
    payload: LoginRequest,
    response: Response,
    session_factory: sessionmaker[Session] = Depends(get_session_factory),  # noqa: B008
    auth_settings: AuthSettings = Depends(get_auth_settings),  # noqa: B008
) -> LoginResponse:
    """Authenticate a user and establish a database-backed session via HttpOnly cookie."""
    try:
        result = authenticate_and_create_session(
            session_factory,
            email=payload.email,
            password=payload.password,
            session_ttl_seconds=auth_settings.session_ttl_seconds,
        )
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication failed due to an internal error.",
        ) from exc

    _set_auth_cookies(
        response,
        auth_settings=auth_settings,
        raw_session_token=result.raw_session_token,
        raw_csrf_token=result.raw_csrf_token,
    )

    return LoginResponse(
        user_id=result.user.user_id,
        email=result.user.email,
        full_name=result.user.full_name,
    )


@router.post(
    "/logout",
    response_model=LogoutResponse,
    status_code=status.HTTP_200_OK,
)
def logout(
    response: Response,
    current_session: AuthenticatedSession = Depends(require_csrf),  # noqa: B008
    session_factory: sessionmaker[Session] = Depends(get_session_factory),  # noqa: B008
    auth_settings: AuthSettings = Depends(get_auth_settings),  # noqa: B008
) -> LogoutResponse:
    """Revoke the current database session and clear auth/CSRF cookies."""
    try:
        revoke_session(session_factory, session_id=current_session.session_id)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Logout failed due to an internal error.",
        ) from exc

    _clear_auth_cookies(response, auth_settings=auth_settings)
    return LogoutResponse(status="logged_out")
