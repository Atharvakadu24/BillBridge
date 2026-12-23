"""Add SECURITY DEFINER list_user_organizations function owned by lookup role.

Revision ID: 0006_list_user_organizations
Revises: 0005_narrow_lookup_owner
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0006_list_user_organizations"
down_revision: str | None = "0005_narrow_lookup_owner"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOOKUP_ROLE = "billbridge_membership_lookup"


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    app_role = _get_app_role_identifier()

    op.execute(
        """
        CREATE FUNCTION public.list_user_organizations(p_user_id uuid)
        RETURNS TABLE (org_id uuid, org_name text, role text)
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT
                o.id AS org_id,
                o.name::text AS org_name,
                m.role::text AS role
            FROM public.memberships m
            JOIN public.organizations o ON o.id = m.org_id
            JOIN public.users u ON u.id = m.user_id
            WHERE m.user_id = p_user_id
              AND u.is_active = true
            ORDER BY o.created_at ASC, o.id ASC;
        $$
        """
    )
    op.execute(f"ALTER FUNCTION public.list_user_organizations(uuid) OWNER TO {LOOKUP_ROLE}")
    op.execute("REVOKE ALL ON FUNCTION public.list_user_organizations(uuid) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION public.list_user_organizations(uuid) TO {app_role}")


def downgrade() -> None:
    app_role = _get_app_role_identifier()
    op.execute(f"REVOKE ALL ON FUNCTION public.list_user_organizations(uuid) FROM {app_role}")
    op.execute("DROP FUNCTION IF EXISTS public.list_user_organizations(uuid)")
