"""Password hashing and JWT authentication utilities for KREUU."""

from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, hashed_password: str) -> bool:
    try:
        return _password_hasher.verify(hashed_password, password)
    except (InvalidHashError, VerificationError):
        return False


def _jwt_settings() -> tuple[str, str, int]:
    from app.core.config import settings

    if not settings.SECRET_KEY:
        raise RuntimeError("SECRET_KEY is not configured. Set SECRET_KEY in your .env file.")
    return settings.SECRET_KEY, settings.ALGORITHM, settings.ACCESS_TOKEN_EXPIRE_MINUTES


def create_access_token(subject: str) -> str:
    import jwt

    secret_key, algorithm, expire_minutes = _jwt_settings()
    expire = datetime.now(timezone.utc) + timedelta(minutes=expire_minutes)

    payload = {
        "sub": subject,
        "exp": expire,
    }

    return jwt.encode(
        payload,
        secret_key,
        algorithm=algorithm,
    )


def verify_access_token(token: str) -> dict | None:
    import jwt

    secret_key, algorithm, _ = _jwt_settings()
    try:
        payload = jwt.decode(
            token,
            secret_key,
            algorithms=[algorithm],
        )

        if not payload.get("sub"):
            return None

        return payload

    except jwt.InvalidTokenError:
        return None
