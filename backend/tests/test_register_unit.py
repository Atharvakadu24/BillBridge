import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.auth.router import get_session_factory
from app.auth.schemas import RegisterRequest
from app.main import app

pytestmark = pytest.mark.unit


def test_register_request_normalizes_email_and_org_name_without_trimming_password() -> None:
    req = RegisterRequest(
        email="  Finance.Owner@Example.COM  ",
        password="  passphrase-with-spaces  ",
        organization_name="  Acme Exports Pvt Ltd  ",
        full_name="  Test Owner  ",
    )

    assert req.email == "finance.owner@example.com"
    assert req.password == "  passphrase-with-spaces  "
    assert req.organization_name == "Acme Exports Pvt Ltd"
    assert req.full_name == "Test Owner"


@pytest.mark.parametrize(
    "bad_email",
    [
        "",
        "   ",
        "not-an-email",
        "@example.com",
        "user@localhost",
        "user@-example.com",
        "user@example-.com",
        "user name@example.com",
    ],
)
def test_register_request_rejects_invalid_email(bad_email: str) -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(
            email=bad_email,
            password="valid-password-123",
            organization_name="Acme Corp",
        )


@pytest.mark.parametrize(
    "bad_password",
    [
        "",
        "short",
        "1234567",
        "        ",
        "x" * 129,
    ],
)
def test_register_request_rejects_invalid_password(bad_password: str) -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(
            email="user@example.com",
            password=bad_password,
            organization_name="Acme Corp",
        )


@pytest.mark.parametrize("bad_org_name", ["", "   ", "\t\n"])
def test_register_request_rejects_blank_organization_name(bad_org_name: str) -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(
            email="user@example.com",
            password="valid-password-123",
            organization_name=bad_org_name,
        )


@pytest.mark.parametrize(
    "extra_field",
    [
        {"org_id": str(uuid.uuid4())},
        {"user_id": str(uuid.uuid4())},
        {"role": "owner"},
        {"password_hash": "$argon2id$fake"},
        {"token_hash": "abc"},
        {"is_active": False},
    ],
)
def test_register_request_forbids_client_supplied_security_fields(
    extra_field: dict[str, object],
) -> None:
    payload: dict[str, object] = {
        "email": "user@example.com",
        "password": "valid-password-123",
        "organization_name": "Acme Corp",
        **extra_field,
    }
    with pytest.raises(ValidationError):
        RegisterRequest(**payload)


def test_register_endpoint_masks_internal_sqlalchemy_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(*args: object, **kwargs: object) -> object:
        raise SQLAlchemyError("SENSITIVE SQL: password_hash='leak'")

    monkeypatch.setattr("app.auth.router.register_user_with_organization", _boom)
    app.dependency_overrides[get_session_factory] = lambda: object()
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/auth/register",
            json={
                "email": "user@example.com",
                "password": "valid-password-123",
                "organization_name": "Acme Corp",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 500
    assert response.json() == {"detail": "Registration failed due to an internal error."}
    assert "SENSITIVE SQL" not in response.text
