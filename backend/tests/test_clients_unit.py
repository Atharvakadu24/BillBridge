from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.clients.schemas import ClientCreateRequest, ClientUpdateRequest

pytestmark = pytest.mark.unit


def test_client_create_request_normalizes_fields_and_defaults_ledger_mapping() -> None:
    req = ClientCreateRequest(
        name="  Bharat   Exports   LLP ",
        gstin=" 27aaacb1234f1z5 ",
        state_code=" mh ",
    )

    assert req.name == "Bharat Exports LLP"
    assert req.gstin == "27AAACB1234F1Z5"
    assert req.state_code == "MH"
    assert req.ledger_mapping == {}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "Valid Name", "state_code": "M"},
        {"name": "Valid Name", "state_code": "MAH"},
        {"name": "Valid Name", "ledger_mapping": ["not", "a", "dict"]},
        {"name": "Valid Name", "org_id": str(uuid.uuid4())},
        {"name": "Valid Name", "id": str(uuid.uuid4())},
        {"name": "Valid Name", "archived_at": "2026-01-01T00:00:00Z"},
    ],
)
def test_client_create_request_rejects_invalid_or_forbidden_fields(
    kwargs: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        ClientCreateRequest(**kwargs)  # type: ignore[arg-type]


def test_client_update_request_distinguishes_omitted_and_explicit_null() -> None:
    req = ClientUpdateRequest(gstin=None)
    assert "gstin" in req.model_fields_set
    assert req.gstin is None
    assert "state_code" not in req.model_fields_set
    assert "name" not in req.model_fields_set
    assert "ledger_mapping" not in req.model_fields_set

    with pytest.raises(ValidationError):
        ClientUpdateRequest(name=None)

    with pytest.raises(ValidationError):
        ClientUpdateRequest(ledger_mapping=None)

    with pytest.raises(ValidationError):
        ClientUpdateRequest(org_id=str(uuid.uuid4()))  # type: ignore[call-arg]
