import pytest

from app.auth.passwords import hash_password, needs_rehash, verify_password

pytestmark = pytest.mark.unit


def test_correct_password_verifies_successfully() -> None:
    plaintext = "correct-horse-battery-staple"
    stored_hash = hash_password(plaintext)

    assert stored_hash.startswith("$argon2id$")
    assert plaintext not in stored_hash
    assert verify_password(plaintext, stored_hash) is True
    assert needs_rehash(stored_hash) is False


def test_incorrect_password_fails_verification() -> None:
    stored_hash = hash_password("synthetic-passphrase-1")

    assert verify_password("wrong-passphrase", stored_hash) is False


def test_same_password_produces_distinct_salted_hashes() -> None:
    plaintext = "identical-synthetic-password"
    hash_1 = hash_password(plaintext)
    hash_2 = hash_password(plaintext)

    assert hash_1 != hash_2
    assert verify_password(plaintext, hash_1) is True
    assert verify_password(plaintext, hash_2) is True


@pytest.mark.parametrize(
    "malformed_hash",
    [
        "",
        "   ",
        "not-a-valid-phc-hash",
        "$2b$12$invalidbcryptstring",
        "$argon2id$v=19$m=65536,t=3,p=4$corrupted",
    ],
)
def test_malformed_stored_hash_is_handled_safely(malformed_hash: str) -> None:
    assert verify_password("any-password", malformed_hash) is False
    assert needs_rehash(malformed_hash) is False


def test_empty_or_blank_password_is_rejected() -> None:
    with pytest.raises(ValueError, match="empty"):
        hash_password("")

    with pytest.raises(ValueError, match="empty"):
        hash_password("   ")

    stored_hash = hash_password("valid-synthetic-password")
    assert verify_password("", stored_hash) is False
