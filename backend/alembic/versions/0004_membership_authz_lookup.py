"""Add SECURITY DEFINER membership role lookup function for pre-context authorization.

Revision ID: 0004_membership_authz_lookup
Revises: 0003_session_csrf_token_hash
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0004_membership_authz_lookup"
down_revision: str | None = "0003_session_csrf_token_hash"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(
        """
        CREATE FUNCTION public.resolve_user_org_role(p_user_id uuid, p_org_id uuid)
        RETURNS text
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT m.role
            FROM public.memberships m
            JOIN public.organizations o ON o.id = m.org_id
            JOIN public.users u ON u.id = m.user_id
            WHERE m.user_id = p_user_id
              AND m.org_id = p_org_id
              AND u.is_active = true
            LIMIT 1;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.resolve_user_org_role(uuid, uuid) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION public.resolve_user_org_role(uuid, uuid) TO {app_role}")


def downgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(f"REVOKE ALL ON FUNCTION public.resolve_user_org_role(uuid, uuid) FROM {app_role}")
    op.execute("DROP FUNCTION IF EXISTS public.resolve_user_org_role(uuid, uuid)")
