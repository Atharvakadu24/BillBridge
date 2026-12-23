"""Transfer resolve_user_org_role ownership to dedicated least-privilege role.

Revision ID: 0005_narrow_lookup_owner
Revises: 0004_membership_authz_lookup
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0005_narrow_lookup_owner"
down_revision: str | None = "0004_membership_authz_lookup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOOKUP_ROLE = "billbridge_membership_lookup"


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def _get_migration_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().migration_user, "migration_user")
    return f'"{role_name}"'


def upgrade() -> None:
    app_role = _get_app_role_identifier()

    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{LOOKUP_ROLE}') THEN
                CREATE ROLE {LOOKUP_ROLE}
                    WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT BYPASSRLS;
            ELSE
                ALTER ROLE {LOOKUP_ROLE}
                    WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT BYPASSRLS;
            END IF;
        END
        $$;
        """
    )

    op.execute(f"GRANT USAGE ON SCHEMA public TO {LOOKUP_ROLE}")
    op.execute(
        f"GRANT SELECT ON TABLE public.memberships, public.organizations, public.users "
        f"TO {LOOKUP_ROLE}"
    )
    op.execute(f"ALTER FUNCTION public.resolve_user_org_role(uuid, uuid) OWNER TO {LOOKUP_ROLE}")
    op.execute("REVOKE ALL ON FUNCTION public.resolve_user_org_role(uuid, uuid) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION public.resolve_user_org_role(uuid, uuid) TO {app_role}")


def downgrade() -> None:
    migration_role = _get_migration_role_identifier()

    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM pg_proc p
                JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'public'
                  AND p.proname = 'resolve_user_org_role'
            ) THEN
                ALTER FUNCTION public.resolve_user_org_role(uuid, uuid)
                    OWNER TO {migration_role};
            END IF;
        END
        $$;
        """
    )

    # Revoke only database-local grants. The cluster-wide NOLOGIN role is intentionally
    # retained so downgrading one database does not break other databases in the cluster.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{LOOKUP_ROLE}') THEN
                REVOKE ALL PRIVILEGES ON TABLE
                    public.memberships, public.organizations, public.users
                    FROM {LOOKUP_ROLE};
                REVOKE ALL ON SCHEMA public FROM {LOOKUP_ROLE};
            END IF;
        END
        $$;
        """
    )
