"""Authentication and token service for KREUU (`app/services/`).

Combines:
- Database-backed FastAPI route helpers (`register_user`, `authenticate_user`)
  using SQLAlchemy `AsyncSession`, Argon2 password hashing, and PyJWT access
  tokens from `app.core.security`.
- Service-layer `AuthService`, `UserRecord`, `TokenPayload`, and
  `UserRepositoryProtocol` (`InMemoryUserRepository` default) for decoupled
  service/unit workflows.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Protocol, runtime_checkable

from app.services.exceptions import KreuuServiceError

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.user import User
    from app.schemas.user import UserCreate


class AuthenticationError(KreuuServiceError):
    """Raised when registration, login, or bearer token verification fails."""

    def __init__(self, message: str, *, code: str = "authentication_failed") -> None:
        super().__init__(message, code=code)


class UserAlreadyExistsError(AuthenticationError):
    """Raised when attempting to register an already-taken email address."""

    def __init__(self, email: str) -> None:
        super().__init__(
            f"A user with email {email!r} already exists",
            code="user_already_exists",
        )
        self.email = email


@dataclass
class UserRecord:
    """Canonical user entity aligned with `app/models/user.py`."""

    id: uuid.UUID
    email: str
    display_name: str
    hashed_password: str
    is_active: bool = True
    roles: tuple[str, ...] = ("member",)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class TokenPayload:
    """Verified bearer token claims."""

    user_id: uuid.UUID
    email: str
    roles: tuple[str, ...]
    issued_at: int
    expires_at: int


@runtime_checkable
class UserRepositoryProtocol(Protocol):
    """Persistence boundary for user lookup and creation (implemented by DB layer)."""

    async def get_by_email(self, email: str) -> UserRecord | None: ...

    async def get_by_id(self, user_id: uuid.UUID) -> UserRecord | None: ...

    async def create(self, user: UserRecord) -> UserRecord: ...


class InMemoryUserRepository:
    """In-memory user store for local development, tests, and mock-first parallel work."""

    def __init__(self) -> None:
        self._by_id: dict[uuid.UUID, UserRecord] = {}
        self._by_email: dict[str, UserRecord] = {}

    async def get_by_email(self, email: str) -> UserRecord | None:
        return self._by_email.get(email.strip().lower())

    async def get_by_id(self, user_id: uuid.UUID) -> UserRecord | None:
        return self._by_id.get(user_id)

    async def create(self, user: UserRecord) -> UserRecord:
        normalised_email = user.email.strip().lower()
        if normalised_email in self._by_email:
            raise UserAlreadyExistsError(normalised_email)
        self._by_id[user.id] = user
        self._by_email[normalised_email] = user
        return user


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    """Hash a plaintext password using scrypt with a random 16-byte salt."""
    if not password or len(password) < 8:
        raise AuthenticationError(
            "Password must be at least 8 characters long",
            code="weak_password",
        )
    used_salt = salt if salt is not None else secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=used_salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    salt_b64 = base64.urlsafe_b64encode(used_salt).decode("ascii")
    hash_b64 = base64.urlsafe_b64encode(derived).decode("ascii")
    return f"scrypt$16384$8$1${salt_b64}${hash_b64}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored `scrypt$...` hash in constant time."""
    try:
        scheme, n_str, r_str, p_str, salt_b64, expected_b64 = stored_hash.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.urlsafe_b64decode(salt_b64.encode("ascii"))
        expected = base64.urlsafe_b64decode(expected_b64.encode("ascii"))
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_str),
            r=int(r_str),
            p=int(p_str),
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    except (ValueError, TypeError):
        return False


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode((segment + padding).encode("ascii"))


class AuthService:
    """Concrete authentication & authorisation service matching `AuthServiceProtocol`."""

    def __init__(
        self,
        *,
        user_repository: UserRepositoryProtocol | None = None,
        secret_key: str | None = None,
        token_ttl_seconds: int = 3600,
        min_password_length: int = 12,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._repo: UserRepositoryProtocol = user_repository or InMemoryUserRepository()
        self._secret_key = (
            secret_key
            if secret_key is not None
            else os.getenv("SECRET_KEY", "")
        )
        self._token_ttl = token_ttl_seconds
        self._min_password_length = min_password_length
        self._clock = clock

    async def register_user(
        self,
        *,
        email: str,
        display_name: str,
        password: str,
        roles: tuple[str, ...] = ("member",),
    ) -> UserRecord:
        normalised_email = email.strip().lower()
        clean_name = display_name.strip()
        if "@" not in normalised_email or "." not in normalised_email.split("@")[-1]:
            raise AuthenticationError("Invalid email address", code="invalid_email")
        if len(clean_name) < 2 or len(clean_name) > 100:
            raise AuthenticationError(
                "display_name must be between 2 and 100 characters",
                code="invalid_display_name",
            )
        if len(password) < self._min_password_length or len(password) > 128:
            raise AuthenticationError(
                f"Password must be between {self._min_password_length} and 128 characters",
                code="weak_password",
            )

        existing = await self._repo.get_by_email(normalised_email)
        if existing is not None:
            raise UserAlreadyExistsError(normalised_email)

        record = UserRecord(
            id=uuid.uuid4(),
            email=normalised_email,
            display_name=clean_name,
            hashed_password=hash_password(password),
            is_active=True,
            roles=tuple(roles),
        )
        return await self._repo.create(record)

    async def authenticate_user(self, *, email: str, password: str) -> UserRecord | None:
        normalised_email = email.strip().lower()
        user = await self._repo.get_by_email(normalised_email)
        if user is None or not user.is_active:
            return None
        if not verify_password(password, user.hashed_password):
            return None
        return user

    def create_access_token(self, user: UserRecord) -> str:
        """Issue an HS256 JWT-formatted access token for an authenticated user."""
        if not self._secret_key:
            raise AuthenticationError(
                "SECRET_KEY is not configured for token signing",
                code="missing_secret_key",
            )
        now = int(self._clock())
        header = {"alg": "HS256", "typ": "JWT"}
        payload: dict[str, Any] = {
            "sub": str(user.id),
            "email": user.email,
            "roles": list(user.roles),
            "iat": now,
            "exp": now + self._token_ttl,
        }
        header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        sig = hmac.new(
            self._secret_key.encode("utf-8"),
            signing_input,
            hashlib.sha256,
        ).digest()
        return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"

    def verify_access_token(self, token: str) -> TokenPayload:
        """Validate an HS256 JWT token's signature and expiration."""
        if not self._secret_key:
            raise AuthenticationError(
                "SECRET_KEY is not configured for token verification",
                code="missing_secret_key",
            )
        parts = token.split(".")
        if len(parts) != 3:
            raise AuthenticationError("Malformed access token", code="invalid_token")

        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(
            self._secret_key.encode("utf-8"),
            signing_input,
            hashlib.sha256,
        ).digest()

        try:
            provided_sig = _b64url_decode(sig_b64)
        except Exception as exc:
            raise AuthenticationError("Malformed token signature", code="invalid_token") from exc

        if not hmac.compare_digest(expected_sig, provided_sig):
            raise AuthenticationError("Invalid token signature", code="invalid_token")

        try:
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
            exp = int(payload["exp"])
            iat = int(payload["iat"])
            user_id = uuid.UUID(str(payload["sub"]))
            email = str(payload["email"])
            roles = tuple(str(r) for r in payload.get("roles", ("member",)))
        except Exception as exc:
            raise AuthenticationError("Invalid token claims", code="invalid_token") from exc

        if int(self._clock()) >= exp:
            raise AuthenticationError("Access token has expired", code="token_expired")

        return TokenPayload(
            user_id=user_id,
            email=email,
            roles=roles,
            issued_at=iat,
            expires_at=exp,
        )


# --- Database-backed auth functions used by `app/api/auth.py` ---------------


async def register_user(
    db: AsyncSession,
    user_data: UserCreate,
) -> User:
    """Register a new user in PostgreSQL using Argon2 password hashing."""
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from app.core import security as core_security
    from app.models.user import User

    normalized_email = str(user_data.email).strip().lower()

    existing_user = await db.execute(
        select(User).where(User.email == normalized_email)
    )
    if existing_user.scalar_one_or_none():
        raise ValueError("An account with this email already exists.")

    new_user = User(
        email=normalized_email,
        display_name=user_data.display_name.strip(),
        hashed_password=core_security.hash_password(user_data.password),
    )

    try:
        db.add(new_user)
        await db.commit()
        await db.refresh(new_user)
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError("An account with this email already exists.") from exc

    return new_user


async def authenticate_user(
    db: AsyncSession,
    email: str,
    password: str,
) -> tuple[User, str] | None:
    """Authenticate a user against PostgreSQL and return `(user, access_token)`."""
    from sqlalchemy import select

    from app.core import security as core_security
    from app.models.user import User

    normalized_email = email.strip().lower()

    result = await db.execute(
        select(User).where(User.email == normalized_email)
    )
    user = result.scalar_one_or_none()

    if not user:
        return None
    if not core_security.verify_password(password, user.hashed_password):
        return None
    if not user.is_active:
        return None

    access_token = core_security.create_access_token(str(user.id))
    return user, access_token
