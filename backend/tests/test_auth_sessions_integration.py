from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie

import pytest
from argon2 import PasswordHasher, Type
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.auth.dependencies import get_auth_settings, get_session_factory
from app.auth.passwords import needs_rehash, verify_password
from app.auth.sessions import validate_session_token
from app.auth.tokens import hash_session_token
from app.config import AuthSettings
from app.db.session import session_scope
from app.db.tenant import get_tenant_context
from app.main import app

pytestmark = pytest.mark.integration


@pytest.fixture()
def api_client(runtime_session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app.dependency_overrides[get_session_factory] = lambda: runtime_session_factory
    app.dependency_overrides[get_auth_settings] = lambda: AuthSettings(
        environment="development",
        cookie_secure=False,
        session_ttl_seconds=3600,
    )
    client = TestClient(app)
    try:
        yield client
    finally:
        app.dependency_overrides.clear()


def _register_synthetic_user(
    api_client: TestClient,
    *,
    email: str = "login.user@example.com",
    password: str = "synthetic-password-123!",
    organization_name: str = "Login Test Org",
) -> dict[str, str]:
    resp = api_client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "organization_name": organization_name,
        },
    )
    assert resp.status_code == 201
    return resp.json()


def _parse_set_cookie_headers(set_cookie_values: list[str]) -> dict[str, SimpleCookie]:
    parsed: dict[str, SimpleCookie] = {}
    for value in set_cookie_values:
        cookie = SimpleCookie()
        cookie.load(value)
        for morsel_name in cookie:
            parsed[morsel_name] = cookie
    return parsed


def test_login_success_sets_secure_cookies_and_stores_only_hashes(
    api_client: TestClient,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    registered = _register_synthetic_user(api_client, email="Login.User@Example.COM")

    resp = api_client.post(
        "/api/v1/auth/login",
        json={"email": "  login.user@example.com  ", "password": "synthetic-password-123!"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "user_id": registered["user_id"],
        "email": "login.user@example.com",
        "full_name": None,
    }

    raw_session = resp.cookies.get("billbridge_session")
    raw_csrf = resp.cookies.get("billbridge_csrf")
    assert raw_session is not None and len(raw_session) >= 43
    assert raw_csrf is not None and len(raw_csrf) >= 43
    assert raw_session != raw_csrf

    # Raw tokens must never appear in response JSON
    assert raw_session not in resp.text
    assert raw_csrf not in resp.text

    cookies = _parse_set_cookie_headers(resp.headers.get_list("set-cookie"))
    sess_morsel = cookies["billbridge_session"]["billbridge_session"]
    csrf_morsel = cookies["billbridge_csrf"]["billbridge_csrf"]

    assert bool(sess_morsel["httponly"]) is True
    assert sess_morsel["samesite"].lower() == "lax"
    assert sess_morsel["path"] == "/"
    assert int(sess_morsel["max-age"]) == 3600

    assert bool(csrf_morsel["httponly"]) is False
    assert csrf_morsel["samesite"].lower() == "lax"
    assert csrf_morsel["path"] == "/"
    assert int(csrf_morsel["max-age"]) == 3600

    # Database stores only SHA-256 hashes
    with migration_engine.connect() as conn:
        row = conn.execute(
            text("SELECT token_hash, csrf_token_hash, expires_at FROM sessions")
        ).one()
        assert row.token_hash == hash_session_token(raw_session)
        assert row.csrf_token_hash == hash_session_token(raw_csrf)
        assert row.token_hash != raw_session
        assert row.csrf_token_hash != raw_csrf
        assert row.expires_at > datetime.now(UTC)

    # Validation succeeds and does not set tenant context
    validated = validate_session_token(runtime_session_factory, raw_session)
    assert validated is not None
    assert validated.user.user_id == uuid.UUID(registered["user_id"])
    with session_scope(runtime_session_factory) as session:
        assert get_tenant_context(session) is None

    # CSRF token cannot be used as the session authentication cookie
    assert validate_session_token(runtime_session_factory, raw_csrf) is None


def test_login_in_production_sets_secure_cookie_flag(
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    _ = migration_engine
    app.dependency_overrides[get_session_factory] = lambda: runtime_session_factory
    app.dependency_overrides[get_auth_settings] = lambda: AuthSettings(
        environment="production",
        cookie_secure=True,
        session_ttl_seconds=1800,
    )
    client = TestClient(app)
    try:
        _register_synthetic_user(client, email="prod.user@example.com")
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "prod.user@example.com", "password": "synthetic-password-123!"},
        )
        assert resp.status_code == 200
        cookies = _parse_set_cookie_headers(resp.headers.get_list("set-cookie"))
        assert bool(cookies["billbridge_session"]["billbridge_session"]["secure"]) is True
        assert bool(cookies["billbridge_csrf"]["billbridge_csrf"]["secure"]) is True
    finally:
        app.dependency_overrides.clear()


def test_login_failures_and_inactive_account_create_no_sessions(
    api_client: TestClient,
    migration_engine: Engine,
) -> None:
    registered = _register_synthetic_user(api_client, email="active.check@example.com")

    # Wrong password
    wrong_pw = api_client.post(
        "/api/v1/auth/login",
        json={"email": "active.check@example.com", "password": "wrong-password"},
    )
    assert wrong_pw.status_code == 401
    assert wrong_pw.json() == {"detail": "Invalid email or password."}

    # Unknown email returns identical generic error
    unknown = api_client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "wrong-password"},
    )
    assert unknown.status_code == 401
    assert unknown.json() == {"detail": "Invalid email or password."}

    # Inactive user
    with migration_engine.begin() as conn:
        conn.execute(
            text("UPDATE users SET is_active = false WHERE id = :id"),
            {"id": uuid.UUID(registered["user_id"])},
        )
    inactive = api_client.post(
        "/api/v1/auth/login",
        json={"email": "active.check@example.com", "password": "synthetic-password-123!"},
    )
    assert inactive.status_code == 401
    assert inactive.json() == {"detail": "Invalid email or password."}

    with migration_engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM sessions")).scalar_one() == 0


def test_login_opportunistically_rehashes_outdated_password_hash(
    api_client: TestClient,
    migration_engine: Engine,
) -> None:
    registered = _register_synthetic_user(api_client, email="rehash.user@example.com")
    outdated_hasher = PasswordHasher(type=Type.ID, time_cost=2, memory_cost=16384, parallelism=1)
    outdated_hash = outdated_hasher.hash("synthetic-password-123!")
    assert needs_rehash(outdated_hash) is True

    with migration_engine.begin() as conn:
        conn.execute(
            text("UPDATE users SET password_hash = :pw WHERE id = :id"),
            {"pw": outdated_hash, "id": uuid.UUID(registered["user_id"])},
        )

    resp = api_client.post(
        "/api/v1/auth/login",
        json={"email": "rehash.user@example.com", "password": "synthetic-password-123!"},
    )
    assert resp.status_code == 200

    with migration_engine.connect() as conn:
        updated_hash = conn.execute(
            text("SELECT password_hash FROM users WHERE id = :id"),
            {"id": uuid.UUID(registered["user_id"])},
        ).scalar_one()
        assert updated_hash != outdated_hash
        assert needs_rehash(updated_hash) is False
        assert verify_password("synthetic-password-123!", updated_hash) is True


def test_session_validation_rejects_expired_revoked_and_inactive_user_sessions(
    api_client: TestClient,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    registered = _register_synthetic_user(api_client, email="lifecycle@example.com")
    resp = api_client.post(
        "/api/v1/auth/login",
        json={"email": "lifecycle@example.com", "password": "synthetic-password-123!"},
    )
    assert resp.status_code == 200
    raw_token = resp.cookies["billbridge_session"]

    assert validate_session_token(runtime_session_factory, "invalid-token") is None

    # Inactive user invalidates existing session validation
    with migration_engine.begin() as conn:
        conn.execute(
            text("UPDATE users SET is_active = false WHERE id = :id"),
            {"id": uuid.UUID(registered["user_id"])},
        )
    assert validate_session_token(runtime_session_factory, raw_token) is None

    # Reactivate user, then expire session
    with migration_engine.begin() as conn:
        conn.execute(
            text("UPDATE users SET is_active = true WHERE id = :id"),
            {"id": uuid.UUID(registered["user_id"])},
        )
        conn.execute(
            text("UPDATE sessions SET expires_at = :past"),
            {"past": datetime.now(UTC) - timedelta(minutes=1)},
        )
    assert validate_session_token(runtime_session_factory, raw_token) is None


def test_csrf_enforcement_and_single_session_logout(
    api_client: TestClient,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    _register_synthetic_user(api_client, email="multi.session@example.com")

    # Create two independent sessions for the same user
    login_1 = api_client.post(
        "/api/v1/auth/login",
        json={"email": "multi.session@example.com", "password": "synthetic-password-123!"},
    )
    session_1 = login_1.cookies["billbridge_session"]
    csrf_1 = login_1.cookies["billbridge_csrf"]

    login_2 = api_client.post(
        "/api/v1/auth/login",
        json={"email": "multi.session@example.com", "password": "synthetic-password-123!"},
    )
    session_2 = login_2.cookies["billbridge_session"]

    # Note: TestClient jar holds login_2's cookies now; test explicitly with session_1 & csrf_1
    # 1. Missing CSRF header -> 403
    api_client.cookies.clear()
    api_client.cookies.set("billbridge_session", session_1)
    api_client.cookies.set("billbridge_csrf", csrf_1)
    r_no_header = api_client.post("/api/v1/auth/logout")
    assert r_no_header.status_code == 403

    # 2. Missing CSRF cookie -> 403
    api_client.cookies.clear()
    api_client.cookies.set("billbridge_session", session_1)
    r_no_cookie = api_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_1})
    assert r_no_cookie.status_code == 403

    # 3. Mismatched header and cookie -> 403
    api_client.cookies.clear()
    api_client.cookies.set("billbridge_session", session_1)
    api_client.cookies.set("billbridge_csrf", csrf_1)
    r_mismatch = api_client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": "wrong-csrf-token"},
    )
    assert r_mismatch.status_code == 403

    # 4. Matching cookie & header that do not match stored session hash -> 403
    api_client.cookies.clear()
    api_client.cookies.set("billbridge_session", session_1)
    api_client.cookies.set("billbridge_csrf", "forged-token")
    r_wrong_hash = api_client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": "forged-token"},
    )
    assert r_wrong_hash.status_code == 403

    # Session 1 is still valid after failed CSRF attempts
    assert validate_session_token(runtime_session_factory, session_1) is not None

    # 5. Valid logout revokes only session_1 and clears both cookies
    api_client.cookies.clear()
    api_client.cookies.set("billbridge_session", session_1)
    api_client.cookies.set("billbridge_csrf", csrf_1)
    r_logout = api_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_1})
    assert r_logout.status_code == 200
    assert r_logout.json() == {"status": "logged_out"}

    cleared_cookies = _parse_set_cookie_headers(r_logout.headers.get_list("set-cookie"))
    assert int(cleared_cookies["billbridge_session"]["billbridge_session"]["max-age"]) == 0
    assert int(cleared_cookies["billbridge_csrf"]["billbridge_csrf"]["max-age"]) == 0

    assert validate_session_token(runtime_session_factory, session_1) is None
    assert validate_session_token(runtime_session_factory, session_2) is not None

    with migration_engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM sessions")).scalar_one() == 1

    # 6. Repeating logout with revoked session fails safely with 401
    api_client.cookies.clear()
    api_client.cookies.set("billbridge_session", session_1)
    api_client.cookies.set("billbridge_csrf", csrf_1)
    r_repeat = api_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_1})
    assert r_repeat.status_code == 401


def test_conditional_rehash_does_not_overwrite_concurrent_password_change(
    api_client: TestClient,
    migration_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.auth import passwords as auth_passwords

    registered = _register_synthetic_user(api_client, email="concurrent.rehash@example.com")
    user_id = uuid.UUID(registered["user_id"])

    outdated_hasher = PasswordHasher(type=Type.ID, time_cost=2, memory_cost=16384, parallelism=1)
    outdated_hash = outdated_hasher.hash("synthetic-password-123!")
    concurrent_new_hash = auth_passwords.hash_password("new-concurrent-password-789!")

    with migration_engine.begin() as conn:
        conn.execute(
            text("UPDATE users SET password_hash = :pw WHERE id = :id"),
            {"pw": outdated_hash, "id": user_id},
        )

    def _simulate_concurrent_change_during_rehash(password: str) -> str:
        with migration_engine.begin() as conn:
            conn.execute(
                text("UPDATE users SET password_hash = :pw WHERE id = :id"),
                {"pw": concurrent_new_hash, "id": user_id},
            )
        return auth_passwords.hash_password(password)

    monkeypatch.setattr(
        "app.auth.sessions.hash_password",
        _simulate_concurrent_change_during_rehash,
    )

    resp = api_client.post(
        "/api/v1/auth/login",
        json={"email": "concurrent.rehash@example.com", "password": "synthetic-password-123!"},
    )
    assert resp.status_code == 401
    assert resp.json() == {"detail": "Invalid email or password."}

    with migration_engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM sessions")).scalar_one() == 0
        stored_hash = conn.execute(
            text("SELECT password_hash FROM users WHERE id = :id"),
            {"id": user_id},
        ).scalar_one()
        assert stored_hash == concurrent_new_hash
        assert verify_password("new-concurrent-password-789!", stored_hash) is True


def test_logout_without_session_cookie_returns_401_and_preserves_sessions(
    api_client: TestClient,
    migration_engine: Engine,
) -> None:
    _register_synthetic_user(api_client, email="nocookie.logout@example.com")
    login_resp = api_client.post(
        "/api/v1/auth/login",
        json={"email": "nocookie.logout@example.com", "password": "synthetic-password-123!"},
    )
    assert login_resp.status_code == 200

    api_client.cookies.clear()
    api_client.cookies.set("billbridge_csrf", "dummy-csrf")
    logout_resp = api_client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": "dummy-csrf"},
    )
    assert logout_resp.status_code == 401

    with migration_engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM sessions")).scalar_one() == 1
