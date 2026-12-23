from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.auth.dependencies import get_current_user, get_session_factory
from app.auth.sessions import AuthenticatedUser
from app.organizations.schemas import OrganizationListResponse
from app.organizations.service import list_user_organizations

router = APIRouter(prefix="/api/v1/organizations", tags=["organizations"])


@router.get(
    "",
    response_model=OrganizationListResponse,
    status_code=status.HTTP_200_OK,
)
def get_organizations(
    current_user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    session_factory: sessionmaker[Session] = Depends(get_session_factory),  # noqa: B008
) -> OrganizationListResponse:
    """List organizations to which the authenticated user belongs."""
    try:
        organizations = list_user_organizations(
            session_factory,
            user_id=current_user.user_id,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list organizations.",
        ) from exc

    return OrganizationListResponse(organizations=organizations)
