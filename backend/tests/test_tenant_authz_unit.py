from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.auth.authorization import has_minimum_role, verify_org_membership
from app.auth.dependencies import (
    ORG_ID_HEADER_NAME,
    get_requested_org_id,
    get_tenant_session,
    require_min_role,
)
from app.auth.sessions import AuthenticatedUser

pytestmark = pytest.mark.unit


def _make_request(headers: dict[str, str] | None = None) -> Request:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()
    ]
    return Request({"type": "http", "headers": raw_headers})


@pytest.mark.parametrize(
    ("actual", "minimum", "expected"),
    [
        ("owner", "viewer", True),
        ("owner", "accountant", True),
        ("owner", "owner", True),
        ("accountant", "viewer", True),
        ("accountant", "accountant", True),
        ("accountant", "owner", False),
        ("viewer", "viewer", True),
        ("viewer", "accountant", False),
        ("viewer", "owner", False),
        ("superadmin", "viewer", False),
        ("", "viewer", False),
        ("owner", "unknown", False),
    ],
)
def test_has_minimum_role_matrix(actual: str, minimum: str, expected: bool) -> None:
    assert has_minimum_role(actual, minimum) is expected


def test_require_min_role_rejects_unknown_minimum_role() -> None:
    with pytest.raises(ValueError, match="Unsupported minimum role"):
        require_min_role("admin")


def test_get_requested_org_id_validates_header() -> None:
    org_id = uuid.uuid4()
    assert get_requested_org_id(_make_request({ORG_ID_HEADER_NAME: str(org_id)})) == org_id

    for bad_headers in ({}, {ORG_ID_HEADER_NAME: "   "}, {ORG_ID_HEADER_NAME: "not-a-uuid"}):
        with pytest.raises(HTTPException) as exc_info:
            get_requested_org_id(_make_request(bad_headers))
        assert exc_info.value.status_code == 400


def test_verify_org_membership_validates_types_and_fails_closed_on_unknown_role() -> None:
    class _FakeResult:
        def __init__(self, value: Any) -> None:
            self._value = value

        def scalar_one_or_none(self) -> Any:
            return self._value

    class _FakeSession:
        def __init__(self, return_val: Any) -> None:
            self._return_val = return_val

        def execute(self, *args: Any, **kwargs: Any) -> _FakeResult:
            return _FakeResult(self._return_val)

    with pytest.raises(TypeError):
        verify_org_membership(_FakeSession("owner"), user_id="bad", org_id=uuid.uuid4())  # type: ignore[arg-type]

    with pytest.raises(TypeError):
        verify_org_membership(_FakeSession("owner"), user_id=uuid.uuid4(), org_id="bad")  # type: ignore[arg-type]

    assert (
        verify_org_membership(
            _FakeSession("unknown_role"),
            user_id=uuid.uuid4(),
            org_id=uuid.uuid4(),
        )
        is None
    )
    assert (
        verify_org_membership(
            _FakeSession("accountant"),
            user_id=uuid.uuid4(),
            org_id=uuid.uuid4(),
        )
        == "accountant"
    )


def test_get_tenant_session_never_sets_context_when_membership_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_context_calls: list[uuid.UUID] = []

    @contextmanager
    def _fake_scope(_factory: Any) -> Any:
        yield object()

    def _spy_set_tenant_context(_session: Any, org_id: uuid.UUID) -> None:
        set_context_calls.append(org_id)

    monkeypatch.setattr("app.auth.dependencies.session_scope", _fake_scope)
    monkeypatch.setattr("app.auth.dependencies.verify_org_membership", lambda *a, **kw: None)
    monkeypatch.setattr("app.auth.dependencies.set_tenant_context", _spy_set_tenant_context)

    gen = get_tenant_session(
        current_user=AuthenticatedUser(user_id=uuid.uuid4(), email="u@example.com", full_name=None),
        org_id=uuid.uuid4(),
        session_factory=object(),  # type: ignore[arg-type]
    )
    with pytest.raises(HTTPException) as exc_info:
        next(gen)

    assert exc_info.value.status_code == 403
    assert set_context_calls == []
