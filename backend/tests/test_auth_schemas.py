import pytest
from pydantic import ValidationError

from app.schemas.auth import LoginRequest


def test_login_request_accepts_valid_email_and_password() -> None:
    request = LoginRequest(
        email="Patient@Example.com",
        password="correct-horse-battery",
    )

    assert request.email == "patient@example.com"
    assert request.password == "correct-horse-battery"


def test_login_request_rejects_password_over_72_utf8_bytes() -> None:
    with pytest.raises(ValidationError, match="72-byte"):
        LoginRequest(email="patient@example.com", password="\u00e9" * 37)


def test_login_request_requires_password() -> None:
    with pytest.raises(ValidationError):
        LoginRequest(email="patient@example.com")


def test_login_request_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        LoginRequest(
            email="patient@example.com",
            password="correct-horse-battery",
            role="admin",
        )
