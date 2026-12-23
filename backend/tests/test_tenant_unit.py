import uuid
from typing import Any

import pytest

from app.db.tenant import (
    TENANT_SETTING_NAME,
    clear_tenant_context,
    get_tenant_context,
    set_tenant_context,
)

pytestmark = pytest.mark.unit


class _FakeResult:
    def __init__(self, scalar_value: Any = None) -> None:
        self._scalar_value = scalar_value

    def scalar_one_or_none(self) -> Any:
        return self._scalar_value


class _FakeSession:
    def __init__(self, *, in_tx: bool, scalar_value: Any = None) -> None:
        self._in_tx = in_tx
        self._scalar_value = scalar_value
        self.executed: list[tuple[str, dict[str, Any] | None]] = []

    def in_transaction(self) -> bool:
        return self._in_tx

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        self.executed.append((str(statement), params))
        return _FakeResult(self._scalar_value)


def test_set_tenant_context_requires_uuid() -> None:
    session = _FakeSession(in_tx=True)
    with pytest.raises(TypeError, match="uuid.UUID"):
        set_tenant_context(session, "not-a-uuid")  # type: ignore[arg-type]


def test_set_tenant_context_requires_active_transaction() -> None:
    session = _FakeSession(in_tx=False)
    with pytest.raises(RuntimeError, match="active database transaction"):
        set_tenant_context(session, uuid.uuid4())


def test_clear_tenant_context_requires_active_transaction() -> None:
    session = _FakeSession(in_tx=False)
    with pytest.raises(RuntimeError, match="active database transaction"):
        clear_tenant_context(session)


def test_set_tenant_context_uses_parameterized_local_set_config() -> None:
    org_id = uuid.uuid4()
    session = _FakeSession(in_tx=True)

    set_tenant_context(session, org_id)

    assert len(session.executed) == 1
    sql_text, params = session.executed[0]
    assert "set_config(:setting_name, :org_id, true)" in sql_text
    assert params == {"setting_name": TENANT_SETTING_NAME, "org_id": str(org_id)}


def test_get_tenant_context_handles_unset_and_valid_uuid() -> None:
    empty_session = _FakeSession(in_tx=True, scalar_value=None)
    assert get_tenant_context(empty_session) is None

    org_id = uuid.uuid4()
    populated_session = _FakeSession(in_tx=True, scalar_value=str(org_id))
    assert get_tenant_context(populated_session) == org_id
