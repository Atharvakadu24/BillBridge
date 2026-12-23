from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.auth.dependencies import get_auth_settings, get_session_factory
from app.auth.router import router as auth_router
from app.clients.router import router as clients_router
from app.config import AuthSettings, DatabaseSettings
from app.db.session import session_scope
from app.db.tenant import get_tenant_context
from app.models import Client
from app.organizations.router import router as organizations_router
from tests.conftest import build_alembic_config

pytestmark = pytest.mark.integration


def _build_clients_test_app(runtime_session_factory: sessionmaker[Session]) -> FastAPI:
    test_app = FastAPI()
    test_app.include_router(auth_router)
    test_app.include_router(organizations_router)
    test_app.include_router(clients_router)
    test_app.dependency_overrides[get_session_factory] = lambda: runtime_session_factory
    test_app.dependency_overrides[get_auth_settings] = lambda: AuthSettings(
        environment="development",
        cookie_secure=False,
        session_ttl_seconds=3600,
    )
    return test_app


@pytest.fixture()
def client_api(runtime_session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    test_app = _build_clients_test_app(runtime_session_factory)
    client = TestClient(test_app)
    try:
        yield client
    finally:
        test_app.dependency_overrides.clear()


def _register_and_login(
    api: TestClient,
    *,
    email: str,
    organization_name: str,
) -> tuple[uuid.UUID, uuid.UUID, str, str]:
    reg = api.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "synthetic-password-123!",
            "organization_name": organization_name,
        },
    )
    assert reg.status_code == 201
    reg_body = reg.json()

    login = api.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "synthetic-password-123!"},
    )
    assert login.status_code == 200
    return (
        uuid.UUID(reg_body["user_id"]),
        uuid.UUID(reg_body["organization_id"]),
        login.cookies["billbridge_session"],
        login.cookies["billbridge_csrf"],
    )


def _set_auth(api: TestClient, *, session_token: str, csrf_token: str | None = None) -> None:
    api.cookies.clear()
    api.cookies.set("billbridge_session", session_token)
    if csrf_token is not None:
        api.cookies.set("billbridge_csrf", csrf_token)


def test_client_crud_patch_null_vs_omitted_and_archive_lifecycle(
    client_api: TestClient,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    _user_id, org_id, session_tok, csrf_tok = _register_and_login(
        client_api,
        email="owner.clients@example.com",
        organization_name="Clients Org",
    )
    _set_auth(client_api, session_token=session_tok, csrf_token=csrf_tok)
    headers = {"X-Org-Id": str(org_id), "X-CSRF-Token": csrf_tok}

    # Create client
    c1 = client_api.post(
        "/api/v1/clients",
        headers=headers,
        json={
            "name": "  Acme   Suppliers  ",
            "gstin": "27aaacb1234f1z5",
            "state_code": "mh",
            "ledger_mapping": {"expense_account": "Purchases"},
        },
    )
    assert c1.status_code == 201
    c1_body = c1.json()
    c1_id = c1_body["id"]
    assert c1_body["org_id"] == str(org_id)
    assert c1_body["name"] == "Acme Suppliers"
    assert c1_body["gstin"] == "27AAACB1234F1Z5"
    assert c1_body["state_code"] == "MH"
    assert c1_body["ledger_mapping"] == {"expense_account": "Purchases"}
    assert c1_body["archived_at"] is None

    # Create second client for pagination
    c2 = client_api.post(
        "/api/v1/clients",
        headers=headers,
        json={"name": "Beta Logistics"},
    )
    assert c2.status_code == 201

    # List with pagination
    r_list = client_api.get("/api/v1/clients?limit=1&offset=0", headers={"X-Org-Id": str(org_id)})
    assert r_list.status_code == 200
    assert len(r_list.json()["clients"]) == 1
    assert r_list.json()["clients"][0]["id"] == c1_id

    # Retrieve by ID
    r_get = client_api.get(f"/api/v1/clients/{c1_id}", headers={"X-Org-Id": str(org_id)})
    assert r_get.status_code == 200
    assert r_get.json()["name"] == "Acme Suppliers"

    # PATCH explicit null clears gstin while omitted fields stay intact
    r_patch = client_api.patch(
        f"/api/v1/clients/{c1_id}",
        headers=headers,
        json={"gstin": None},
    )
    assert r_patch.status_code == 200
    patched = r_patch.json()
    assert patched["gstin"] is None
    assert patched["state_code"] == "MH"
    assert patched["name"] == "Acme Suppliers"
    assert patched["ledger_mapping"] == {"expense_account": "Purchases"}

    # Archive client
    r_arch = client_api.post(f"/api/v1/clients/{c1_id}/archive", headers=headers)
    assert r_arch.status_code == 200
    assert r_arch.json()["archived_at"] is not None

    # Excluded from default listing, included when include_archived=true, retrievable by ID
    r_default_list = client_api.get("/api/v1/clients", headers={"X-Org-Id": str(org_id)})
    assert [c["id"] for c in r_default_list.json()["clients"]] == [c2.json()["id"]]

    r_all_list = client_api.get(
        "/api/v1/clients?include_archived=true",
        headers={"X-Org-Id": str(org_id)},
    )
    assert len(r_all_list.json()["clients"]) == 2

    r_get_archived = client_api.get(f"/api/v1/clients/{c1_id}", headers={"X-Org-Id": str(org_id)})
    assert r_get_archived.status_code == 200
    assert r_get_archived.json()["archived_at"] is not None

    # Prevent update or repeated archival on archived client
    assert (
        client_api.patch(
            f"/api/v1/clients/{c1_id}",
            headers=headers,
            json={"name": "Renamed"},
        ).status_code
        == 409
    )
    assert client_api.post(f"/api/v1/clients/{c1_id}/archive", headers=headers).status_code == 409

    # Pooled connection has no leaked tenant context
    with session_scope(runtime_session_factory) as session:
        assert get_tenant_context(session) is None


def test_client_name_uniqueness_per_org_and_cross_org_isolation(
    client_api: TestClient,
) -> None:
    _u_a, org_a_id, sess_a, csrf_a = _register_and_login(
        client_api,
        email="org.a.clients@example.com",
        organization_name="Org A",
    )
    _u_b, org_b_id, sess_b, csrf_b = _register_and_login(
        client_api,
        email="org.b.clients@example.com",
        organization_name="Org B",
    )

    _set_auth(client_api, session_token=sess_a, csrf_token=csrf_a)
    headers_a = {"X-Org-Id": str(org_a_id), "X-CSRF-Token": csrf_a}
    r_a1 = client_api.post("/api/v1/clients", headers=headers_a, json={"name": "Shared Name"})
    assert r_a1.status_code == 201
    client_a_id = r_a1.json()["id"]

    # Duplicate case/whitespace variant in Org A -> 409
    r_dup = client_api.post(
        "/api/v1/clients",
        headers=headers_a,
        json={"name": "  shared   name "},
    )
    assert r_dup.status_code == 409

    # Same name in Org B -> 201
    _set_auth(client_api, session_token=sess_b, csrf_token=csrf_b)
    headers_b = {"X-Org-Id": str(org_b_id), "X-CSRF-Token": csrf_b}
    r_b1 = client_api.post("/api/v1/clients", headers=headers_b, json={"name": "Shared Name"})
    assert r_b1.status_code == 201

    # Org B cannot list, get, update, or archive Org A's client UUID
    r_list_b = client_api.get("/api/v1/clients", headers={"X-Org-Id": str(org_b_id)})
    assert [c["id"] for c in r_list_b.json()["clients"]] == [r_b1.json()["id"]]

    assert (
        client_api.get(
            f"/api/v1/clients/{client_a_id}",
            headers={"X-Org-Id": str(org_b_id)},
        ).status_code
        == 404
    )
    assert (
        client_api.patch(
            f"/api/v1/clients/{client_a_id}",
            headers=headers_b,
            json={"name": "Tampered"},
        ).status_code
        == 404
    )
    assert (
        client_api.post(
            f"/api/v1/clients/{client_a_id}/archive",
            headers=headers_b,
        ).status_code
        == 404
    )


@pytest.mark.parametrize(
    ("method", "path_suffix", "json_body"),
    [
        ("GET", "", None),
        ("POST", "", {"name": "New Client"}),
        ("GET", "/{client_id}", None),
        ("PATCH", "/{client_id}", {"name": "Updated"}),
        ("POST", "/{client_id}/archive", None),
    ],
)
def test_client_endpoints_enforce_authentication_and_roles(
    client_api: TestClient,
    migration_engine: Engine,
    method: str,
    path_suffix: str,
    json_body: dict[str, object] | None,
) -> None:
    user_id, org_id, sess_tok, csrf_tok = _register_and_login(
        client_api,
        email="roles.clients@example.com",
        organization_name="Roles Clients Org",
    )
    _set_auth(client_api, session_token=sess_tok, csrf_token=csrf_tok)
    created = client_api.post(
        "/api/v1/clients",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf_tok},
        json={"name": "Role Target Client"},
    )
    assert created.status_code == 201
    client_id = created.json()["id"]
    path = f"/api/v1/clients{path_suffix.format(client_id=client_id)}"

    # 1. Unauthenticated -> 401
    client_api.cookies.clear()
    r_unauth = client_api.request(
        method,
        path,
        headers={"X-Org-Id": str(org_id)},
        json=json_body,
    )
    assert r_unauth.status_code == 401

    # 2. Viewer: GET allowed (200), mutations forbidden (403)
    with migration_engine.begin() as conn:
        conn.execute(
            text("UPDATE memberships SET role = 'viewer' WHERE user_id = :u AND org_id = :o"),
            {"u": user_id, "o": org_id},
        )
    _set_auth(client_api, session_token=sess_tok, csrf_token=csrf_tok)
    r_viewer = client_api.request(
        method,
        path,
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf_tok},
        json=json_body,
    )
    if method == "GET":
        assert r_viewer.status_code == 200
    else:
        assert r_viewer.status_code == 403


def test_clients_rls_runtime_privileges_and_migration_0007_reversibility(
    client_api: TestClient,
    migrated_test_db: DatabaseSettings,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    _u, org_id, sess_tok, csrf_tok = _register_and_login(
        client_api,
        email="rls.clients@example.com",
        organization_name="RLS Clients Org",
    )
    _set_auth(client_api, session_token=sess_tok, csrf_token=csrf_tok)
    created = client_api.post(
        "/api/v1/clients",
        headers={"X-Org-Id": str(org_id), "X-CSRF-Token": csrf_tok},
        json={"name": "RLS Protected Client"},
    )
    assert created.status_code == 201

    # 1. Without app.org_id, runtime role sees 0 clients
    with session_scope(runtime_session_factory) as session:
        assert session.query(Client).all() == []

    # 2. Runtime role cannot DELETE from clients
    with pytest.raises(ProgrammingError):
        with session_scope(runtime_session_factory) as session:
            session.execute(text("DELETE FROM clients"))

    # 3. Runtime role owns 0 tables and has only SELECT, INSERT, UPDATE on clients
    with migration_engine.connect() as conn:
        owner = conn.execute(
            text(
                "SELECT tableowner FROM pg_tables WHERE schemaname='public' AND tablename='clients'"
            )
        ).scalar_one()
        assert owner != migrated_test_db.app_user

        grants = conn.execute(
            text(
                "SELECT privilege_type FROM information_schema.role_table_grants "
                "WHERE grantee = :app_user AND table_schema = 'public' AND table_name = 'clients'"
            ),
            {"app_user": migrated_test_db.app_user},
        ).scalars()
        assert set(grants) == {"SELECT", "INSERT", "UPDATE"}

    # 4. Migration 0007 downgrade and re-upgrade
    cfg = build_alembic_config(migrated_test_db)
    command.downgrade(cfg, "0006_list_user_organizations")
    with migration_engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_tables WHERE schemaname='public' AND tablename='clients'")
        ).fetchone()
        assert exists is None

    command.upgrade(cfg, "head")
    with migration_engine.connect() as conn:
        exists_again = conn.execute(
            text("SELECT 1 FROM pg_tables WHERE schemaname='public' AND tablename='clients'")
        ).fetchone()
        assert exists_again is not None
