from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import declarative_base

from app.core.config import settings


def build_async_database_config(raw_url: URL | str) -> tuple[URL, dict[str, Any]]:
    """Build SQLAlchemy asyncpg URL + connect_args, translating `sslmode` for cloud Postgres/Supabase."""
    url = make_url(raw_url)
    query = dict(url.query)
    connect_args: dict[str, Any] = {}

    sslmode = query.pop("sslmode", None)
    if isinstance(sslmode, (list, tuple)):
        sslmode = sslmode[0] if sslmode else None

    if sslmode and str(sslmode).lower() != "disable":
        connect_args["ssl"] = "require"
    elif url.host and ("supabase.co" in url.host or "supabase.com" in url.host):
        connect_args["ssl"] = "require"

    # Strip `sslmode` because asyncpg raises TypeError if passed in URL query params.
    clean_url = url.set(query=query)
    return clean_url, connect_args


DATABASE_URL, _CONNECT_ARGS = build_async_database_config(settings.postgres_asyncpg_url())

engine = create_async_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args=_CONNECT_ARGS,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    expire_on_commit=False,
    autoflush=False,
)

# Kept so existing imports of SessionLocal still work.
SessionLocal = AsyncSessionLocal

Base = declarative_base()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
