import hashlib
import re

import pytest

from app.auth.tokens import (
    SESSION_TOKEN_BYTES,
    generate_session_token,
    hash_session_token,
    issue_session_token,
)

pytestmark = pytest.mark.unit

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def test_generated_tokens_are_sufficiently_long_and_unpredictable() -> None:
    assert SESSION_TOKEN_BYTES >= 32
    tokens = {generate_session_token() for _ in range(100)}

    assert len(tokens) == 100
    for token in tokens:
        assert len(token) >= 43


def test_hashing_is_deterministic_and_matches_sha256_hex() -> None:
    raw_token = generate_session_token()
    digest_1 = hash_session_token(raw_token)
    digest_2 = hash_session_token(raw_token)

    assert digest_1 == digest_2
    assert _SHA256_HEX_RE.match(digest_1)
    assert digest_1 == hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def test_different_tokens_produce_different_hashes() -> None:
    token_1 = generate_session_token()
    token_2 = generate_session_token()

    assert token_1 != token_2
    assert hash_session_token(token_1) != hash_session_token(token_2)


def test_issued_token_keeps_raw_and_hash_distinct_and_unlogged() -> None:
    issued = issue_session_token()

    assert issued.raw_token != issued.token_hash
    assert _SHA256_HEX_RE.match(issued.token_hash)
    assert issued.token_hash == hash_session_token(issued.raw_token)
    assert issued.raw_token not in repr(issued)
    assert issued.token_hash not in repr(issued)


def test_empty_or_blank_token_raises_value_error() -> None:
    with pytest.raises(ValueError, match="empty"):
        hash_session_token("")

    with pytest.raises(ValueError, match="empty"):
        hash_session_token("   ")
