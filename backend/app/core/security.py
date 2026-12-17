"""Password and JWT helpers for authentication flows."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from jose import JWTError, jwt
from jose.exceptions import JWTClaimsError
from passlib.context import CryptContext

from app.core.config import settings

PASSWORD_CONTEXT = CryptContext(schemes=["bcrypt"], deprecated="auto")
USER_ROLES = frozenset({"patient", "parent", "doctor", "admin"})
BCRYPT_MAX_PASSWORD_BYTES = 72


def _jwt_secret() -> str:
    configured_secret = settings.JWT_SECRET_KEY
    secret = (
        configured_secret.get_secret_value() if configured_secret is not None else ""
    )
    if len(secret.encode("utf-8")) < 32:
        raise RuntimeError("JWT_SECRET_KEY must be configured with at least 32 bytes")
    return secret


def _password_bytes(password: str) -> int:
    if not isinstance(password, str):
        raise TypeError("Password must be a string")
    return len(password.encode("utf-8"))


def hash_password(password: str) -> str:
    """Return a bcrypt hash for a password of at most 72 UTF-8 bytes."""
    if _password_bytes(password) > BCRYPT_MAX_PASSWORD_BYTES:
        raise ValueError("Password exceeds bcrypt's 72-byte input limit")
    return PASSWORD_CONTEXT.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a password against its stored hash without raising on bad hashes."""
    if _password_bytes(password) > BCRYPT_MAX_PASSWORD_BYTES:
        return False
    try:
        return PASSWORD_CONTEXT.verify(password, password_hash)
    except (TypeError, ValueError):
        return False


def create_access_token(
    user_id: UUID | str,
    role: str,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed access token containing the user's ID and role."""
    if not isinstance(role, str) or role not in USER_ROLES:
        raise ValueError("Unsupported user role")
    try:
        subject = str(UUID(str(user_id)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("user_id must be a valid UUID") from exc

    lifetime = (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    if lifetime <= timedelta(0):
        raise ValueError("Token lifetime must be positive")

    issued_at = datetime.now(UTC)
    claims = {
        "sub": subject,
        "role": role,
        "iat": issued_at,
        "exp": issued_at + lifetime,
    }
    return jwt.encode(
        claims,
        _jwt_secret(),
        algorithm=settings.JWT_ALGORITHM,
    )


def decode_access_token(token: str) -> dict[str, Any]:
    """Validate a signed, unexpired access token and return its claims."""
    if not isinstance(token, str) or not token:
        raise JWTError("Invalid access token")

    claims = jwt.decode(
        token,
        _jwt_secret(),
        algorithms=[settings.JWT_ALGORITHM],
        options={
            "require_exp": True,
            "require_iat": True,
            "require_sub": True,
        },
    )

    try:
        UUID(claims["sub"])
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise JWTClaimsError("Invalid subject claim") from exc

    role = claims.get("role")
    if not isinstance(role, str) or role not in USER_ROLES:
        raise JWTClaimsError("Invalid role claim")

    return claims
