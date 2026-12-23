from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authorization import TenantContext
from app.auth.dependencies import require_csrf, require_min_role
from app.auth.sessions import AuthenticatedSession
from app.clients.schemas import (
    ClientCreateRequest,
    ClientListResponse,
    ClientResponse,
    ClientUpdateRequest,
)
from app.clients.service import (
    ArchivedClientError,
    ClientNotFoundError,
    DuplicateClientNameError,
    archive_client,
    create_client,
    get_client,
    list_clients,
    update_client,
)

router = APIRouter(prefix="/api/v1/clients", tags=["clients"])


@router.get(
    "",
    response_model=ClientListResponse,
    status_code=status.HTTP_200_OK,
)
def list_org_clients(
    include_archived: bool = False,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    tenant: TenantContext = Depends(require_min_role("viewer")),  # noqa: B008
) -> ClientListResponse:
    """List clients in the authorized organization (excludes archived by default)."""
    try:
        clients = list_clients(
            tenant.session,
            org_id=tenant.org_id,
            include_archived=include_archived,
            limit=limit,
            offset=offset,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list clients.",
        ) from exc
    return ClientListResponse(
        clients=[ClientResponse.model_validate(c) for c in clients],
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=ClientResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_org_client(
    payload: ClientCreateRequest,
    _csrf: AuthenticatedSession = Depends(require_csrf),  # noqa: B008
    tenant: TenantContext = Depends(require_min_role("accountant")),  # noqa: B008
) -> ClientResponse:
    """Create a client in the authorized organization."""
    try:
        client = create_client(
            tenant.session,
            org_id=tenant.org_id,
            name=payload.name,
            gstin=payload.gstin,
            state_code=payload.state_code,
            ledger_mapping=payload.ledger_mapping,
        )
    except DuplicateClientNameError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A client with this name already exists in this organization.",
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create client.",
        ) from exc
    return ClientResponse.model_validate(client)


@router.get(
    "/{client_id}",
    response_model=ClientResponse,
    status_code=status.HTTP_200_OK,
)
def get_org_client(
    client_id: uuid.UUID,
    tenant: TenantContext = Depends(require_min_role("viewer")),  # noqa: B008
) -> ClientResponse:
    """Retrieve a single client (active or archived) in the authorized organization."""
    try:
        client = get_client(tenant.session, org_id=tenant.org_id, client_id=client_id)
    except ClientNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Client not found.",
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve client.",
        ) from exc
    return ClientResponse.model_validate(client)


@router.patch(
    "/{client_id}",
    response_model=ClientResponse,
    status_code=status.HTTP_200_OK,
)
def update_org_client(
    client_id: uuid.UUID,
    payload: ClientUpdateRequest,
    _csrf: AuthenticatedSession = Depends(require_csrf),  # noqa: B008
    tenant: TenantContext = Depends(require_min_role("accountant")),  # noqa: B008
) -> ClientResponse:
    """Partially update an active client in the authorized organization."""
    updates = {field_name: getattr(payload, field_name) for field_name in payload.model_fields_set}
    try:
        client = update_client(
            tenant.session,
            org_id=tenant.org_id,
            client_id=client_id,
            updates=updates,
        )
    except ClientNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Client not found.",
        ) from exc
    except ArchivedClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Archived clients cannot be modified.",
        ) from exc
    except DuplicateClientNameError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A client with this name already exists in this organization.",
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update client.",
        ) from exc
    return ClientResponse.model_validate(client)


@router.post(
    "/{client_id}/archive",
    response_model=ClientResponse,
    status_code=status.HTTP_200_OK,
)
def archive_org_client(
    client_id: uuid.UUID,
    _csrf: AuthenticatedSession = Depends(require_csrf),  # noqa: B008
    tenant: TenantContext = Depends(require_min_role("accountant")),  # noqa: B008
) -> ClientResponse:
    """Archive an active client in the authorized organization."""
    try:
        client = archive_client(tenant.session, org_id=tenant.org_id, client_id=client_id)
    except ClientNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Client not found.",
        ) from exc
    except ArchivedClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Client is already archived.",
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to archive client.",
        ) from exc
    return ClientResponse.model_validate(client)
