from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.auth.authorization import TenantContext
from app.auth.dependencies import (
    get_auth_settings,
    get_current_user,
    get_session_factory,
    get_tenant_session,
    require_min_role,
)
from app.auth.router import router as auth_router
from app.auth.sessions import AuthenticatedUser
from app.config import AuthSettings, DatabaseSettings
from app.db.session import session_scope
from app.db.tenant import get_tenant_context
from app.models import Organization
from tests.conftest import build_alembic_config

pytestmark = pytest.mark.integration


def _build_test_app(runtime_session_factory: sessionmaker[Session]) -> FastAPI:
    test_app = FastAPI()
    test_app.include_router(auth_router)

    @test_app.get("/_test/me")
    def _me(user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, str]:  # noqa: B008
        return {"user_id": str(user.user_id), "email": user.email}

    @test_app.get("/_test/org")
    def _org(tenant: TenantContext = Depends(get_tenant_session)) -> dict[str, str | None]:  # noqa: B008
        org = tenant.session.get(Organization, tenant.org_id)
        ctx = get_tenant_context(tenant.session)
        return {
            "user_id": str(tenant.user_id),
            "org_id": str(tenant.org_id),
            "role": tenant.role,
            "org_name": org.name if org else None,
            "pg_org_context": str(ctx) if ctx else None,
        }

    @test_app.get("/_test/roles/viewer")
    def _viewer_route(
        tenant: TenantContext = Depends(require_min_role("viewer")),  # noqa: B008
    ) -> dict[str, str]:
        return {"role": tenant.role}

    @test_app.get("/_test/roles/accountant")
    def _accountant_route(
        tenant: TenantContext = Depends(require_min_role("accountant")),  # noqa: B008
    ) -> dict[str, str]:
        return {"role": tenant.role}

    @test_app.get("/_test/roles/owner")
    def _owner_route(
        tenant: TenantContext = Depends(require_min_role("owner")),  # noqa: B008
    ) -> dict[str, str]:
        return {"role": tenant.role}

    test_app.dependency_overrides[get_session_factory] = lambda: runtime_session_factory
    test_app.dependency_overrides[get_auth_settings] = lambda: AuthSettings(
        environment="development",
        cookie_secure=False,
        session_ttl_seconds=3600,
    )
    return test_app


@pytest.fixture()
def authz_client(runtime_session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    test_app = _build_test_app(runtime_session_factory)
    client = TestClient(test_app)
    try:
        yield client
    finally:
        test_app.dependency_overrides.clear()


def _register_and_login(
    client: TestClient,
    *,
    email: str,
    organization_name: str,
) -> tuple[uuid.UUID, uuid.UUID, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "synthetic-password-123!",
            "organization_name": organization_name,
        },
    )
    assert reg.status_code == 201
    reg_body = reg.json()

    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "synthetic-password-123!"},
    )
    assert login.status_code == 200
    token = login.cookies["billbridge_session"]
    return uuid.UUID(reg_body["user_id"]), uuid.UUID(reg_body["organization_id"]), token


def test_authenticated_user_dependency_rejects_invalid_and_inactive(
    authz_client: TestClient,
    migration_engine: Engine,
) -> None:
    # Missing session cookie
    authz_client.cookies.clear()
    assert authz_client.get("/_test/me").status_code == 401

    user_id, _org_id, token = _register_and_login(
        authz_client,
        email="authuser@example.com",
        organization_name="Auth User Org",
    )

    # Valid session resolves persisted user (ignoring client-supplied user_id query/header)
    authz_client.cookies.clear()
    authz_client.cookies.set("billbridge_session", token)
    r_ok = authz_client.get(
        f"/_test/me?user_id={uuid.uuid4()}",
        headers={"X-User-Id": str(uuid.uuid4())},
    )
    assert r_ok.status_code == 200
    assert r_ok.json() == {"user_id": str(user_id), "email": "authuser@example.com"}

    # Inactive user rejected
    with migration_engine.begin() as conn:
        conn.execute(text("UPDATE users SET is_active = false WHERE id = :id"), {"id": user_id})
    assert authz_client.get("/_test/me").status_code == 401

    # Reactivate user, then expire session
    with migration_engine.begin() as conn:
        conn.execute(text("UPDATE users SET is_active = true WHERE id = :id"), {"id": user_id})
        conn.execute(
            text("UPDATE sessions SET expires_at = :past"),
            {"past": datetime.now(UTC) - timedelta(minutes=1)},
        )
    assert authz_client.get("/_test/me").status_code == 401


def test_membership_authorization_and_rls_context_lifecycle(
    authz_client: TestClient,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_a_id, org_a_id, token_a = _register_and_login(
        authz_client,
        email="tenant.a@example.com",
        organization_name="Tenant A Corp",
    )
    _user_b_id, org_b_id, _token_b = _register_and_login(
        authz_client,
        email="tenant.b@example.com",
        organization_name="Tenant B Corp",
    )

    # 1. User A accesses Org A -> 200, app.org_id set to org_a_id, role read from DB
    authz_client.cookies.clear()
    authz_client.cookies.set("billbridge_session", token_a)
    r_own = authz_client.get(
        "/_test/org",
        headers={"X-Org-Id": str(org_a_id), "X-Role": "viewer"},
    )
    assert r_own.status_code == 200
    assert r_own.json() == {
        "user_id": str(user_a_id),
        "org_id": str(org_a_id),
        "role": "owner",
        "org_name": "Tenant A Corp",
        "pg_org_context": str(org_a_id),
    }

    # 2. Pooled connection does NOT retain tenant context after request completes
    with session_scope(runtime_session_factory) as session:
        assert get_tenant_context(session) is None
        assert session.query(Organization).all() == []

    # 3. Spy on set_tenant_context to prove unauthorized requests NEVER set tenant context
    import app.auth.dependencies as deps

    set_calls: list[uuid.UUID] = []
    real_set_tenant_context = deps.set_tenant_context

    def _spy_set_context(session: Session, org_id: uuid.UUID) -> None:
        set_calls.append(org_id)
        real_set_tenant_context(session, org_id)

    monkeypatch.setattr(deps, "set_tenant_context", _spy_set_context)

    # User A cannot access Org B -> 403, identical message to unknown UUID
    r_other = authz_client.get("/_test/org", headers={"X-Org-Id": str(org_b_id)})
    r_unknown = authz_client.get("/_test/org", headers={"X-Org-Id": str(uuid.uuid4())})
    assert r_other.status_code == 403
    assert r_unknown.status_code == 403
    assert r_other.json() == r_unknown.json() == {"detail": "Organization access denied."}
    assert set_calls == []

    # 4. Verify PUBLIC cannot execute resolve_user_org_role
    with migration_engine.connect() as conn:
        public_exec = conn.execute(
            text(
                "SELECT has_function_privilege("
                "'public', 'public.resolve_user_org_role(uuid, uuid)', 'EXECUTE')"
            )
        ).scalar_one()
        assert public_exec is False


def test_membership_lookup_function_has_dedicated_least_privilege_owner(
    migration_engine: Engine,
    db_settings: DatabaseSettings,
) -> None:
    with migration_engine.connect() as conn:
        # 1. Function owner is billbridge_membership_lookup, not billbridge
        owner = conn.execute(
            text(
                "SELECT r.rolname "
                "FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "JOIN pg_roles r ON r.oid = p.proowner "
                "WHERE n.nspname = 'public' AND p.proname = 'resolve_user_org_role'"
            )
        ).scalar_one()
        assert owner == "billbridge_membership_lookup"
        assert owner != db_settings.migration_user

        # 2. Dedicated role attributes: NOLOGIN, NOSUPERUSER, NOINHERIT, BYPASSRLS
        role_row = conn.execute(
            text(
                "SELECT rolsuper, rolcanlogin, rolinherit, rolcreatedb, "
                "rolcreaterole, rolbypassrls "
                "FROM pg_roles WHERE rolname = 'billbridge_membership_lookup'"
            )
        ).one()
        assert role_row.rolsuper is False
        assert role_row.rolcanlogin is False
        assert role_row.rolinherit is False
        assert role_row.rolcreatedb is False
        assert role_row.rolcreaterole is False
        assert role_row.rolbypassrls is True

        # 3. No application role is a member of billbridge_membership_lookup
        is_member = conn.execute(
            text("SELECT pg_has_role(:app_user, 'billbridge_membership_lookup', 'MEMBER')"),
            {"app_user": db_settings.app_user},
        ).scalar_one()
        assert is_member is False

        # 4. Dedicated role owns zero application tables
        owned_tables = conn.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' "
                "AND tableowner = 'billbridge_membership_lookup'"
            )
        ).all()
        assert owned_tables == []

        # 5. Table privileges restricted strictly to SELECT on memberships/organizations/users
        priv_rows = conn.execute(
            text(
                "SELECT table_name, privilege_type "
                "FROM information_schema.role_table_grants "
                "WHERE grantee = 'billbridge_membership_lookup' "
                "AND table_schema = 'public'"
            )
        ).all()
        assert {(r.table_name, r.privilege_type) for r in priv_rows} == {
            ("memberships", "SELECT"),
            ("organizations", "SELECT"),
            ("users", "SELECT"),
        }

        # 6. billbridge_app can execute, PUBLIC cannot, and billbridge_app still lacks BYPASSRLS
        app_exec = conn.execute(
            text(
                "SELECT has_function_privilege("
                ":app_user, 'public.resolve_user_org_role(uuid, uuid)', 'EXECUTE')"
            ),
            {"app_user": db_settings.app_user},
        ).scalar_one()
        assert app_exec is True

        public_exec = conn.execute(
            text(
                "SELECT has_function_privilege("
                "'public', 'public.resolve_user_org_role(uuid, uuid)', 'EXECUTE')"
            )
        ).scalar_one()
        assert public_exec is False

        app_bypass = conn.execute(
            text("SELECT rolbypassrls FROM pg_roles WHERE rolname = :app_user"),
            {"app_user": db_settings.app_user},
        ).scalar_one()
        assert app_bypass is False


def test_migration_0005_downgrade_and_reupgrade_preserves_cluster_role(
    migrated_test_db: DatabaseSettings,
    migration_engine: Engine,
) -> None:
    cfg = build_alembic_config(migrated_test_db)
    command.downgrade(cfg, "0004_membership_authz_lookup")

    with migration_engine.connect() as conn:
        owner_after_downgrade = conn.execute(
            text(
                "SELECT r.rolname "
                "FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "JOIN pg_roles r ON r.oid = p.proowner "
                "WHERE n.nspname = 'public' AND p.proname = 'resolve_user_org_role'"
            )
        ).scalar_one()
        assert owner_after_downgrade == migrated_test_db.migration_user

        remaining_grants = conn.execute(
            text(
                "SELECT table_name, privilege_type "
                "FROM information_schema.role_table_grants "
                "WHERE grantee = 'billbridge_membership_lookup' "
                "AND table_schema = 'public'"
            )
        ).all()
        assert remaining_grants == []

        role_still_exists = conn.execute(
            text("SELECT rolcanlogin FROM pg_roles WHERE rolname = 'billbridge_membership_lookup'")
        ).scalar_one()
        assert role_still_exists is False

    command.upgrade(cfg, "head")

    with migration_engine.connect() as conn:
        owner_after_reupgrade = conn.execute(
            text(
                "SELECT r.rolname "
                "FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "JOIN pg_roles r ON r.oid = p.proowner "
                "WHERE n.nspname = 'public' AND p.proname = 'resolve_user_org_role'"
            )
        ).scalar_one()
        assert owner_after_reupgrade == "billbridge_membership_lookup"


def test_role_authorization_enforces_owner_accountant_viewer_hierarchy(
    authz_client: TestClient,
    migration_engine: Engine,
) -> None:
    user_id, org_id, token = _register_and_login(
        authz_client,
        email="roles@example.com",
        organization_name="Role Check Org",
    )
    authz_client.cookies.clear()
    authz_client.cookies.set("billbridge_session", token)
    headers = {"X-Org-Id": str(org_id)}

    # Owner can access all three levels
    assert authz_client.get("/_test/roles/viewer", headers=headers).status_code == 200
    assert authz_client.get("/_test/roles/accountant", headers=headers).status_code == 200
    assert authz_client.get("/_test/roles/owner", headers=headers).status_code == 200

    # Downgrade to accountant
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE memberships SET role = 'accountant' "
                "WHERE org_id = :org_id AND user_id = :user_id"
            ),
            {"org_id": org_id, "user_id": user_id},
        )
    assert authz_client.get("/_test/roles/viewer", headers=headers).status_code == 200
    assert authz_client.get("/_test/roles/accountant", headers=headers).status_code == 200
    assert authz_client.get("/_test/roles/owner", headers=headers).status_code == 403

    # Downgrade to viewer
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE memberships SET role = 'viewer' "
                "WHERE org_id = :org_id AND user_id = :user_id"
            ),
            {"org_id": org_id, "user_id": user_id},
        )
    assert authz_client.get("/_test/roles/viewer", headers=headers).status_code == 200
    assert authz_client.get("/_test/roles/accountant", headers=headers).status_code == 403
    assert authz_client.get("/_test/roles/owner", headers=headers).status_code == 403
