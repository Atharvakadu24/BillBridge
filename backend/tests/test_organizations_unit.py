from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.auth.dependencies import get_current_user, get_session_factory
from app.auth.sessions import AuthenticatedUser
from app.main import app
from app.organizations.service import list_user_organizations

pytestmark = pytest.mark.unit


def test_list_user_organizations_requires_uuid() -> None:
    with pytest.raises(TypeError, match="uuid.UUID"):
        list_user_organizations(object(), user_id="not-a-uuid")  # type: ignore[arg-type]


def test_list_user_organizations_filters_unknown_roles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org_1 = uuid.uuid4()
    org_2 = uuid.uuid4()

    class _FakeResult:
        def all(self) -> list[Any]:
            return [
                SimpleNamespace(org_id=org_1, org_name="Valid Org", role="accountant"),
                SimpleNamespace(org_id=org_2, org_name="Bad Role Org", role="superadmin"),
            ]

    class _FakeSession:
        def execute(self, *args: Any, **kwargs: Any) -> _FakeResult:
            return _FakeResult()

    @contextmanager
    def _fake_scope(_factory: Any) -> Any:
        yield _FakeSession()

    monkeypatch.setattr("app.organizations.service.session_scope", _fake_scope)
    items = list_user_organizations(object(), user_id=uuid.uuid4())  # type: ignore[arg-type]

    assert len(items) == 1
    assert items[0].org_id == org_1
    assert items[0].name == "Valid Org"
    assert items[0].role == "accountant"


def test_get_organizations_masks_sqlalchemy_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(*args: object, **kwargs: object) -> object:
        raise SQLAlchemyError("SENSITIVE SQL: memberships")

    monkeypatch.setattr("app.organizations.router.list_user_organizations", _boom)
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        user_id=uuid.uuid4(),
        email="u@example.com",
        full_name=None,
    )
    app.dependency_overrides[get_session_factory] = lambda: object()
    client = TestClient(app)
    try:
        resp = client.get("/api/v1/organizations")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 500
    assert resp.json() == {"detail": "Failed to list organizations."}
    assert "SENSITIVE SQL" not in resp.text
