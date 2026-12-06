"""Authentication services for KREUU."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.models.user import User
from app.schemas.user import UserCreate
from app.core.security import (
    hash_password,
    verify_password,
    create_access_token,
)


async def register_user(
    db: AsyncSession,
    user_data: UserCreate,
) -> User:
    """Register a new user."""

    normalized_email = str(user_data.email).strip().lower()

    existing_user = await db.execute(
        select(User).where(User.email == normalized_email)
    )

    if existing_user.scalar_one_or_none():
        raise ValueError("An account with this email already exists.")

    new_user = User(
        email=normalized_email,
        display_name=user_data.display_name.strip(),
        hashed_password=hash_password(user_data.password),
    )

    try:
        db.add(new_user)
        await db.commit()
        await db.refresh(new_user)

    except IntegrityError:
        await db.rollback()
        raise ValueError("An account with this email already exists.")

    return new_user


async def authenticate_user(
    db: AsyncSession,
    email: str,
    password: str,
) -> tuple[User, str] | None:
    """Authenticate a user and generate an access token."""

    normalized_email = email.strip().lower()

    result = await db.execute(
        select(User).where(User.email == normalized_email)
    )

    user = result.scalar_one_or_none()

    if not user:
        return None

    if not verify_password(password, user.hashed_password):
        return None

    if not user.is_active:
        return None

    access_token = create_access_token(str(user.id))

    return user, access_token