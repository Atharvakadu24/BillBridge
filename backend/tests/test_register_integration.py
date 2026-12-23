from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.auth.passwords import verify_password
from app.auth.router import get_session_factory
from app.db.session import session_scope
from app.db.tenant import set_tenant_context
from app.main import app
from app.models import Membership, Organization

pytestmark = pytest.mark.integration


@pytest.fixture()
def api_client(runtime_session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app.dependency_overrides[get_session_factory] = lambda: runtime_session_factory
    client = TestClient(app)
    try:
        yield client
    finally:
        app.dependency_overrides.clear()


def test_register_creates_user_org_and_owner_membership_under_forced_rls(
    api_client: TestClient,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    raw_password = "synthetic-password-123!"
    response = api_client.post(
        "/api/v1/auth/register",
        json={
            "email": "  Owner.One@Example.COM ",
            "password": raw_password,
            "organization_name": "  Bharat Traders LLP  ",
            "full_name": "  Synthetic Owner  ",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "owner.one@example.com"
    assert body["organization_name"] == "Bharat Traders LLP"
    assert body["full_name"] == "Synthetic Owner"
    assert body["role"] == "owner"
    user_id = uuid.UUID(body["user_id"])
    org_id = uuid.UUID(body["organization_id"])

    # Ensure sensitive fields are never exposed in the response
    for forbidden_key in ("password", "password_hash", "token", "token_hash", "session"):
        assert forbidden_key not in body

    # Verify Argon2id storage and zero sessions created
    with migration_engine.connect() as conn:
        user_row = conn.execute(
            text("SELECT id, email, password_hash FROM users WHERE id = :id"),
            {"id": user_id},
        ).one()
        assert user_row.email == "owner.one@example.com"
        assert user_row.password_hash.startswith("$argon2id$")
        assert raw_password not in user_row.password_hash
        assert verify_password(raw_password, user_row.password_hash) is True

        session_count = conn.execute(text("SELECT COUNT(*) FROM sessions")).scalar_one()
        assert session_count == 0

    # Verify newly created org and owner membership are visible in their own tenant context
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_id)
        org = session.get(Organization, org_id)
        assert org is not None
        assert org.name == "Bharat Traders LLP"

        memberships = session.query(Membership).filter_by(org_id=org_id).all()
        assert len(memberships) == 1
        assert memberships[0].user_id == user_id
        assert memberships[0].role == "owner"

    # Verify a different tenant context cannot read the new organization or membership
    other_org_id = uuid.uuid4()
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, other_org_id)
        assert session.get(Organization, org_id) is None
        assert session.query(Membership).filter_by(org_id=org_id).all() == []


def test_register_duplicate_email_is_rejected_without_partial_records(
    api_client: TestClient,
    migration_engine: Engine,
) -> None:
    first = api_client.post(
        "/api/v1/auth/register",
        json={
            "email": "Duplicate.Check@Example.com",
            "password": "synthetic-password-123!",
            "organization_name": "First Org",
        },
    )
    assert first.status_code == 201

    second = api_client.post(
        "/api/v1/auth/register",
        json={
            "email": "duplicate.check@example.com",
            "password": "another-password-456!",
            "organization_name": "Second Org",
        },
    )
    assert second.status_code == 409
    assert second.json() == {"detail": "An account with this email already exists."}

    with migration_engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM organizations")).scalar_one() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM memberships")).scalar_one() == 1


def test_register_rolls_back_user_if_organization_bootstrap_fails(
    api_client: TestClient,
    migration_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fail_tenant_context(*args: object, **kwargs: object) -> None:
        raise SQLAlchemyError("Simulated bootstrap failure")

    monkeypatch.setattr("app.auth.registration.set_tenant_context", _fail_tenant_context)

    response = api_client.post(
        "/api/v1/auth/register",
        json={
            "email": "rollback.user@example.com",
            "password": "synthetic-password-123!",
            "organization_name": "Rollback Org",
        },
    )
    assert response.status_code == 500
    assert response.json() == {"detail": "Registration failed due to an internal error."}

    with migration_engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM organizations")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM memberships")).scalar_one() == 0


@pytest.mark.parametrize(
    "payload",
    [
        {
            "email": "invalid-email",
            "password": "synthetic-password-123!",
            "organization_name": "Valid Org",
        },
        {
            "email": "valid@example.com",
            "password": "short",
            "organization_name": "Valid Org",
        },
        {
            "email": "valid@example.com",
            "password": "synthetic-password-123!",
            "organization_name": "   ",
        },
        {
            "email": "valid@example.com",
            "password": "synthetic-password-123!",
        },
        {
            "email": "valid@example.com",
            "password": "synthetic-password-123!",
            "organization_name": "Valid Org",
            "org_id": str(uuid.uuid4()),
        },
        {
            "email": "valid@example.com",
            "password": "synthetic-password-123!",
            "organization_name": "Valid Org",
            "role": "accountant",
        },
    ],
)
def test_register_validation_errors_leave_database_empty(
    api_client: TestClient,
    migration_engine: Engine,
    payload: dict[str, str],
) -> None:
    response = api_client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 422

    with migration_engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM organizations")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM memberships")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM sessions")).scalar_one() == 0
