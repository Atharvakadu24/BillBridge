from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.auth.registration import DuplicateEmailError, register_user_with_organization
from app.auth.schemas import RegisterRequest, RegisterResponse

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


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
