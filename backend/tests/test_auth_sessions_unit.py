from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.auth.dependencies import get_session_factory
from app.auth.schemas import LoginRequest
from app.auth.sessions import (
    AuthenticatedSession,
    AuthenticatedUser,
    InvalidCredentialsError,
    LoginResult,
    authenticate_and_create_session,
)
from app.config import AuthSettings
from app.main import app

pytestmark = pytest.mark.unit


def test_auth_settings_cookie_secure_and_ttl_defaults() -> None:
    dev = AuthSettings.from_env({})
    assert dev.environment == "development"
    assert dev.cookie_secure is False
    assert dev.session_ttl_seconds == 86400

    prod = AuthSettings.from_env({"APP_ENV": "production"})
    assert prod.environment == "production"
    assert prod.cookie_secure is True

    with pytest.raises(ValueError, match="AUTH_COOKIE_SECURE"):
        AuthSettings.from_env({"APP_ENV": "production", "AUTH_COOKIE_SECURE": "false"})

    with pytest.raises(ValueError, match="SESSION_TTL_SECONDS"):
        AuthSettings.from_env({"SESSION_TTL_SECONDS": "0"})


def test_login_request_normalizes_email_preserves_password_and_forbids_extra() -> None:
    req = LoginRequest(email="  User.One@Example.COM ", password="  spaced-password  ")
    assert req.email == "user.one@example.com"
    assert req.password == "  spaced-password  "

    with pytest.raises(ValidationError):
        LoginRequest(email="not-an-email", password="secret")

    with pytest.raises(ValidationError):
        LoginRequest(
            email="user@example.com",
            password="secret",
            org_id=str(uuid.uuid4()),  # type: ignore[call-arg]
        )


def test_session_dataclasses_do_not_expose_tokens_in_repr() -> None:
    login_res = LoginResult(
        user=AuthenticatedUser(user_id=uuid.uuid4(), email="u@example.com", full_name=None),
        raw_session_token="raw-session-secret-123",
        raw_csrf_token="raw-csrf-secret-456",
        expires_at=datetime.now(UTC),
    )
    assert "raw-session-secret-123" not in repr(login_res)
    assert "raw-csrf-secret-456" not in repr(login_res)

    auth_sess = AuthenticatedSession(
        session_id=uuid.uuid4(),
        user=login_res.user,
        csrf_token_hash="csrf-hash-secret-789",
        expires_at=login_res.expires_at,
    )
    assert "csrf-hash-secret-789" not in repr(auth_sess)


def test_unknown_email_performs_dummy_argon2_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str]] = []

    class _EmptyResult:
        def scalar_one_or_none(self) -> None:
            return None

    class _FakeSession:
        def execute(self, *args: Any, **kwargs: Any) -> _EmptyResult:
            return _EmptyResult()

    @contextmanager
    def _fake_scope(_factory: Any) -> Any:
        yield _FakeSession()

    def _spy_verify(password: str, stored_hash: str) -> bool:
        calls.append((password, stored_hash))
        return False

    monkeypatch.setattr("app.auth.sessions.session_scope", _fake_scope)
    monkeypatch.setattr("app.auth.sessions.verify_password", _spy_verify)

    with pytest.raises(InvalidCredentialsError):
        authenticate_and_create_session(
            object(),  # type: ignore[arg-type]
            email="missing@example.com",
            password="candidate-password",
            session_ttl_seconds=3600,
        )

    assert len(calls) == 1
    assert calls[0][0] == "candidate-password"
    assert calls[0][1].startswith("$argon2id$")


def test_login_masks_internal_sqlalchemy_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*args: object, **kwargs: object) -> object:
        raise SQLAlchemyError("SENSITIVE SQL: token_hash='leak'")

    monkeypatch.setattr("app.auth.router.authenticate_and_create_session", _boom)
    app.dependency_overrides[get_session_factory] = lambda: object()
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/auth/login",
            json={"email": "user@example.com", "password": "valid-password"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 500
    assert response.json() == {"detail": "Authentication failed due to an internal error."}
    assert "SENSITIVE SQL" not in response.text
