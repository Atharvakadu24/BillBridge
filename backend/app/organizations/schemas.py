from __future__ import annotations

import uuid

from pydantic import BaseModel

from app.auth.authorization import MembershipRole


class OrganizationMembershipItem(BaseModel):
    """Organization summary and the authenticated user's role within it."""

    org_id: uuid.UUID
    name: str
    role: MembershipRole


class OrganizationListResponse(BaseModel):
    """List of organizations to which the authenticated user belongs."""

    organizations: list[OrganizationMembershipItem]
