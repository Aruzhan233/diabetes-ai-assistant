from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from jose import JWTError, jwt
from jose.exceptions import ExpiredSignatureError, JWTClaimsError
from pydantic import SecretStr

from app.core.config import settings
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

TEST_JWT_SECRET = "unit-test-only-secret-key-with-more-than-32-bytes"


@pytest.fixture(autouse=True)
def configured_jwt_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", SecretStr(TEST_JWT_SECRET))


def test_password_hash_is_salted_and_not_plaintext() -> None:
    password = "a-strong-password"

    password_hash = hash_password(password)

    assert password_hash != password
    assert hash_password(password) != password_hash


def test_password_verification_accepts_correct_password_and_rejects_wrong_one() -> None:
    password_hash = hash_password("correct-password")

    assert verify_password("correct-password", password_hash)
    assert not verify_password("incorrect-password", password_hash)


def test_hash_password_rejects_password_over_72_utf8_bytes() -> None:
    password = "é" * 37  # 37 × 2 UTF-8 bytes = 74 bytes

    with pytest.raises(ValueError, match="72-byte"):
        hash_password(password)


def test_verify_password_returns_false_for_password_over_72_utf8_bytes() -> None:
    password_hash = hash_password("valid-password")

    assert not verify_password("é" * 37, password_hash)


def test_jwt_creation_includes_user_id_role_and_timestamps() -> None:
    user_id = uuid4()

    token = create_access_token(user_id, "patient")
    claims = jwt.get_unverified_claims(token)

    assert claims["sub"] == str(user_id)
    assert claims["role"] == "patient"
    assert isinstance(claims["iat"], int)
    assert isinstance(claims["exp"], int)
    assert claims["exp"] > claims["iat"]


def test_valid_jwt_decodes_and_validates_claims() -> None:
    user_id = uuid4()
    token = create_access_token(user_id, "doctor")

    claims = decode_access_token(token)

    assert claims["sub"] == str(user_id)
    assert claims["role"] == "doctor"
    assert claims["exp"] > claims["iat"]


def test_jwt_creation_rejects_invalid_role() -> None:
    with pytest.raises(ValueError, match="Unsupported user role"):
        create_access_token(uuid4(), "superuser")


def test_jwt_creation_rejects_invalid_user_uuid() -> None:
    with pytest.raises(ValueError, match="valid UUID"):
        create_access_token("not-a-uuid", "patient")


@pytest.mark.parametrize("secret", [None, SecretStr("too-short")])
def test_jwt_creation_requires_a_configured_strong_secret(
    monkeypatch: pytest.MonkeyPatch,
    secret: SecretStr | None,
) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", secret)

    with pytest.raises(RuntimeError, match="at least 32 bytes"):
        create_access_token(uuid4(), "patient")


def test_access_token_uses_configured_expiration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "JWT_ACCESS_TOKEN_EXPIRE_MINUTES", 5)

    claims = jwt.get_unverified_claims(create_access_token(uuid4(), "patient"))

    assert claims["exp"] - claims["iat"] == 5 * 60


def test_jwt_with_invalid_signature_is_rejected() -> None:
    token = jwt.encode(
        {
            "sub": str(uuid4()),
            "role": "patient",
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        "a-different-unit-test-secret-key-with-over-32-bytes",
        algorithm="HS256",
    )

    with pytest.raises(JWTError):
        decode_access_token(token)


def test_jwt_with_unsupported_role_claim_is_rejected() -> None:
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": str(uuid4()),
            "role": "superuser",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )

    with pytest.raises(JWTClaimsError, match="Invalid role claim"):
        decode_access_token(token)


def test_jwt_with_invalid_subject_claim_is_rejected() -> None:
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": "not-a-uuid",
            "role": "patient",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )

    with pytest.raises(JWTClaimsError, match="Invalid subject claim"):
        decode_access_token(token)


def test_expired_jwt_is_rejected() -> None:
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": str(uuid4()),
            "role": "patient",
            "iat": now - timedelta(minutes=10),
            "exp": now - timedelta(minutes=1),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )

    with pytest.raises(ExpiredSignatureError):
        decode_access_token(token)
