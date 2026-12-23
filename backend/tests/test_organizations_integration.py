from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.auth.authorization import TenantContext
from app.auth.dependencies import (
    get_auth_settings,
    get_session_factory,
    get_tenant_session,
)
from app.auth.router import router as auth_router
from app.config import AuthSettings, DatabaseSettings
from app.db.session import session_scope
from app.db.tenant import get_tenant_context
from app.models import Organization
from app.organizations.router import router as organizations_router
from tests.conftest import build_alembic_config

pytestmark = pytest.mark.integration


def _build_org_test_app(runtime_session_factory: sessionmaker[Session]) -> FastAPI:
    test_app = FastAPI()
    test_app.include_router(auth_router)
    test_app.include_router(organizations_router)

    @test_app.get("/_test/selected-org")
    def _selected_org(
        other_org_id: uuid.UUID | None = None,
        tenant: TenantContext = Depends(get_tenant_session),  # noqa: B008
    ) -> dict[str, object]:
        own_org = tenant.session.get(Organization, tenant.org_id)
        other_org = tenant.session.get(Organization, other_org_id) if other_org_id else None
        return {
            "org_id": str(tenant.org_id),
            "name": own_org.name if own_org else None,
            "role": tenant.role,
            "other_org_visible": other_org is not None,
        }

    test_app.dependency_overrides[get_session_factory] = lambda: runtime_session_factory
    test_app.dependency_overrides[get_auth_settings] = lambda: AuthSettings(
        environment="development",
        cookie_secure=False,
        session_ttl_seconds=3600,
    )
    return test_app


@pytest.fixture()
def org_client(runtime_session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    test_app = _build_org_test_app(runtime_session_factory)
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
    return (
        uuid.UUID(reg_body["user_id"]),
        uuid.UUID(reg_body["organization_id"]),
        login.cookies["billbridge_session"],
    )


def test_unauthenticated_organization_listing_returns_401(org_client: TestClient) -> None:
    org_client.cookies.clear()
    assert org_client.get("/api/v1/organizations").status_code == 401


def test_organization_listing_supports_zero_one_and_multiple_orgs_isolated_per_user(
    org_client: TestClient,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    user_a_id, org_a1_id, token_a = _register_and_login(
        org_client,
        email="multi.org.a@example.com",
        organization_name="Alpha One",
    )
    user_b_id, org_b1_id, _token_b = _register_and_login(
        org_client,
        email="multi.org.b@example.com",
        organization_name="Beta Only",
    )

    # 1. Single organization
    org_client.cookies.clear()
    org_client.cookies.set("billbridge_session", token_a)
    r_single = org_client.get(
        f"/api/v1/organizations?user_id={user_b_id}",
        headers={"X-User-Id": str(user_b_id), "X-Org-Id": str(org_b1_id)},
    )
    assert r_single.status_code == 200
    assert r_single.json() == {
        "organizations": [
            {"org_id": str(org_a1_id), "name": "Alpha One", "role": "owner"},
        ]
    }

    # 2. Add two more orgs for user_a with accountant and viewer roles
    org_a2_id = uuid.uuid4()
    org_a3_id = uuid.uuid4()
    with migration_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO organizations (id, name) VALUES (:id, :name)"),
            [
                {"id": org_a2_id, "name": "Alpha Two"},
                {"id": org_a3_id, "name": "Alpha Three"},
            ],
        )
        conn.execute(
            text(
                "INSERT INTO memberships (org_id, user_id, role) VALUES (:org_id, :user_id, :role)"
            ),
            [
                {"org_id": org_a2_id, "user_id": user_a_id, "role": "accountant"},
                {"org_id": org_a3_id, "user_id": user_a_id, "role": "viewer"},
            ],
        )

    r_multi = org_client.get("/api/v1/organizations")
    assert r_multi.status_code == 200
    expected_orgs = sorted(
        [
            {"org_id": str(org_a1_id), "name": "Alpha One", "role": "owner"},
            {"org_id": str(org_a2_id), "name": "Alpha Two", "role": "accountant"},
            {"org_id": str(org_a3_id), "name": "Alpha Three", "role": "viewer"},
        ],
        key=lambda item: item["org_id"],
    )
    actual_orgs = sorted(r_multi.json()["organizations"], key=lambda item: item["org_id"])
    assert actual_orgs == expected_orgs

    # 3. Listing does not set tenant context on pooled connections
    with session_scope(runtime_session_factory) as session:
        assert get_tenant_context(session) is None

    # 4. User with zero memberships receives an empty list
    with migration_engine.begin() as conn:
        conn.execute(
            text("DELETE FROM memberships WHERE user_id = :user_id"),
            {"user_id": user_a_id},
        )
    r_empty = org_client.get("/api/v1/organizations")
    assert r_empty.status_code == 200
    assert r_empty.json() == {"organizations": []}


def test_organization_selection_and_switching_via_x_org_id(
    org_client: TestClient,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    user_id, org_a_id, token = _register_and_login(
        org_client,
        email="switcher@example.com",
        organization_name="Org Switch A",
    )
    _other_user_id, unrelated_org_id, _other_token = _register_and_login(
        org_client,
        email="unrelated@example.com",
        organization_name="Unrelated Org",
    )

    org_b_id = uuid.uuid4()
    with migration_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO organizations (id, name) VALUES (:id, :name)"),
            {"id": org_b_id, "name": "Org Switch B"},
        )
        conn.execute(
            text(
                "INSERT INTO memberships (org_id, user_id, role) "
                "VALUES (:org_id, :user_id, 'viewer')"
            ),
            {"org_id": org_b_id, "user_id": user_id},
        )

    org_client.cookies.clear()
    org_client.cookies.set("billbridge_session", token)

    # Select Org A: sees Org A, cannot see Org B
    r_a = org_client.get(
        f"/_test/selected-org?other_org_id={org_b_id}",
        headers={"X-Org-Id": str(org_a_id)},
    )
    assert r_a.status_code == 200
    assert r_a.json() == {
        "org_id": str(org_a_id),
        "name": "Org Switch A",
        "role": "owner",
        "other_org_visible": False,
    }

    # Switch to Org B: sees Org B, cannot see Org A
    r_b = org_client.get(
        f"/_test/selected-org?other_org_id={org_a_id}",
        headers={"X-Org-Id": str(org_b_id)},
    )
    assert r_b.status_code == 200
    assert r_b.json() == {
        "org_id": str(org_b_id),
        "name": "Org Switch B",
        "role": "viewer",
        "other_org_visible": False,
    }

    # Invalid / unauthorized org IDs rejected consistently
    assert (
        org_client.get("/_test/selected-org", headers={"X-Org-Id": "bad-uuid"}).status_code == 400
    )
    assert (
        org_client.get(
            "/_test/selected-org",
            headers={"X-Org-Id": str(unrelated_org_id)},
        ).status_code
        == 403
    )
    assert (
        org_client.get(
            "/_test/selected-org",
            headers={"X-Org-Id": str(uuid.uuid4())},
        ).status_code
        == 403
    )

    # Pooled connection has no leaked tenant context
    with session_scope(runtime_session_factory) as session:
        assert get_tenant_context(session) is None


def test_list_user_organizations_fn_privileges_and_migration_0006_reversibility(
    migrated_test_db: DatabaseSettings,
    migration_engine: Engine,
) -> None:
    with migration_engine.connect() as conn:
        owner = conn.execute(
            text(
                "SELECT r.rolname "
                "FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "JOIN pg_roles r ON r.oid = p.proowner "
                "WHERE n.nspname = 'public' AND p.proname = 'list_user_organizations'"
            )
        ).scalar_one()
        assert owner == "billbridge_membership_lookup"

        app_exec = conn.execute(
            text(
                "SELECT has_function_privilege("
                ":app_user, 'public.list_user_organizations(uuid)', 'EXECUTE')"
            ),
            {"app_user": migrated_test_db.app_user},
        ).scalar_one()
        assert app_exec is True

        public_exec = conn.execute(
            text(
                "SELECT has_function_privilege("
                "'public', 'public.list_user_organizations(uuid)', 'EXECUTE')"
            )
        ).scalar_one()
        assert public_exec is False

        app_bypass = conn.execute(
            text("SELECT rolbypassrls FROM pg_roles WHERE rolname = :app_user"),
            {"app_user": migrated_test_db.app_user},
        ).scalar_one()
        assert app_bypass is False

    cfg = build_alembic_config(migrated_test_db)
    command.downgrade(cfg, "0005_narrow_lookup_owner")
    with migration_engine.connect() as conn:
        fn_exists = conn.execute(
            text(
                "SELECT 1 FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' AND p.proname = 'list_user_organizations'"
            )
        ).fetchone()
        assert fn_exists is None

    command.upgrade(cfg, "head")
    with migration_engine.connect() as conn:
        fn_exists_again = conn.execute(
            text(
                "SELECT 1 FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' AND p.proname = 'list_user_organizations'"
            )
        ).fetchone()
        assert fn_exists_again is not None
