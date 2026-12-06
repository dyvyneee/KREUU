import pytest

from app.core.security import hash_password, verify_password


def test_hash_password_does_not_store_plaintext():
    password = "correct horse battery staple"

    hashed_password = hash_password(password)

    assert hashed_password != password
    assert verify_password(password, hashed_password)


def test_verify_password_rejects_wrong_password():
    hashed_password = hash_password("correct horse battery staple")

    assert not verify_password("incorrect password", hashed_password)


@pytest.mark.parametrize("hashed_password", ["", "not-a-password-hash"])
def test_verify_password_rejects_invalid_hash(hashed_password):
    assert not verify_password("some password", hashed_password)
