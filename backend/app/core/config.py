"""Centralised configuration and `.env` bootstrap for KREUU."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_ENV_FILE = _BACKEND_DIR / ".env"
_ENV_LOADED = False


def load_env(*, force: bool = False) -> None:
    """Load `backend/.env` once into `os.environ` without overriding existing vars.

    Skipped automatically under pytest (unless `force=True`) so a developer's
    local `.env` credentials never leak into isolated test runs.
    """
    global _ENV_LOADED
    if _ENV_LOADED and not force:
        return
    if not force and ("pytest" in sys.modules or os.getenv("KREUU_SKIP_DOTENV") == "1"):
        return
    if _ENV_FILE.is_file():
        load_dotenv(_ENV_FILE, override=False)
    _ENV_LOADED = True


# Populate `os.environ` once on import so modules using `os.getenv(...)`
# (AI router, messaging adapters, timeout config, Celery workers) see `.env`.
load_env()


class Settings(BaseSettings):
    # --- PostgreSQL (set DATABASE_URL for Supabase/cloud, or DB_* for local) ---
    DATABASE_URL: str | None = None
    DB_USER: str = "kreuu_user"
    DB_PASSWORD: str = ""
    DB_HOST: str = "localhost"
    DB_PORT: int = 5432
    DB_NAME: str = "kreuu_db"

    # --- Application & Auth ---
    APP_NAME: str = "KREUU"
    DEBUG: bool = False
    SECRET_KEY: str | None = None
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    ALGORITHM: str = "HS256"

    # --- Redis & Background Processing ---
    REDIS_URL: str = "redis://localhost:6379/0"
    KREUU_CONVERSATION_STORE: Literal["memory", "redis"] = "memory"
    KREUU_DISPATCH_MODE: Literal["in_process", "celery"] = "in_process"

    # --- KREUU Core AI ---
    KREUU_MODEL_PROVIDER: str = "claude"
    ANTHROPIC_API_KEY: str | None = None
    KREUU_CLAUDE_MODEL: str = "claude-sonnet-5-5"
    KREUU_CHECKPOINTER: Literal["memory", "postgres"] = "memory"

    # --- Resilience Timeouts (seconds) ---
    KREUU_AI_TIMEOUT_SECONDS: float = 30.0
    KREUU_DELIVERY_TIMEOUT_SECONDS: float = 10.0
    KREUU_REPLY_DEADLINE_SECONDS: float = 90.0

    # --- Messaging Integrations ---
    TELEGRAM_BOT_TOKEN: str | None = None
    TELEGRAM_BOT_USERNAME: str = "kreuu_bot"
    TELEGRAM_BOT_ID: str | None = None
    TELEGRAM_WEBHOOK_SECRET: str | None = None

    SLACK_BOT_TOKEN: str | None = None
    SLACK_SIGNING_SECRET: str | None = None
    SLACK_BOT_USER_ID: str | None = None

    DISCORD_BOT_TOKEN: str | None = None
    DISCORD_PUBLIC_KEY: str | None = None
    DISCORD_APPLICATION_ID: str | None = None
    DISCORD_BOT_USER_ID: str | None = None

    # --- Sign-ups, waitlist and the team's sign-up dashboard (/app/admin.html) ---
    ADMIN_TOKEN: str | None = None          # long random string; required to view sign-ups
    NOTIFY_EMAIL: str | None = None         # e.g. hello@kreuu.org: gets an email for every new sign-up
    SMTP_HOST: str = "mail.spacemail.com"   # Spacemail (Spaceship) outgoing mail server
    SMTP_PORT: int = 465                    # 465 = SSL, 587 = STARTTLS
    SMTP_USER: str | None = None            # e.g. hello@kreuu.org
    SMTP_PASSWORD: str | None = None
    PUBLIC_FORM_RATE_LIMIT: int = 10        # submissions per IP per minute (anti-spam)

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def postgres_psycopg_dsn(self) -> str:
        """Return a `postgresql://` DSN suitable for psycopg / AsyncPostgresSaver."""
        if self.DATABASE_URL:
            dsn = self.DATABASE_URL.strip()
            for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://", "postgres://"):
                if dsn.startswith(prefix):
                    return "postgresql://" + dsn[len(prefix):]
            return dsn
        return URL.create(
            drivername="postgresql",
            username=self.DB_USER,
            password=self.DB_PASSWORD,
            host=self.DB_HOST,
            port=self.DB_PORT,
            database=self.DB_NAME,
        ).render_as_string(hide_password=False)

    def postgres_asyncpg_url(self) -> URL | str:
        """Return a `postgresql+asyncpg://` URL for SQLAlchemy async engine & Alembic."""
        if self.DATABASE_URL:
            dsn = self.DATABASE_URL.strip()
            if dsn.startswith("postgresql+asyncpg://"):
                return dsn
            for prefix in ("postgresql+psycopg://", "postgresql://", "postgres://"):
                if dsn.startswith(prefix):
                    return "postgresql+asyncpg://" + dsn[len(prefix):]
            return dsn
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.DB_USER,
            password=self.DB_PASSWORD,
            host=self.DB_HOST,
            port=self.DB_PORT,
            database=self.DB_NAME,
        )


settings = Settings()
