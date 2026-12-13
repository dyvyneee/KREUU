"""FastAPI application entrypoint for KREUU."""

from __future__ import annotations

import logging
import os
import sys
import time
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import text

from app.api.auth import router as auth_router
from app.api.organizations import router as organizations_router
from app.api.public import router as public_router
from app.api.webhooks import router as webhooks_router
from app.core.config import Settings, load_env
from app.db.database import engine
from app.integrations.runtime import (
    build_adapters_from_env,
    build_conversation_store_from_env,
    build_dispatcher_from_env,
    build_router_service,
)
from app.integrations.webhook_handler import WebhookHandler

logger = logging.getLogger(__name__)

_TUNNEL_URL_FILE = Path(__file__).resolve().parents[1] / ".tunnel_url"


class TunnelUrlUpdate(BaseModel):
    public_url: str


def _validate_http_url(raw: str) -> str | None:
    cleaned = raw.strip().rstrip("/")
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return cleaned


def _resolve_public_url() -> str | None:
    env_url = os.getenv("KREUU_PUBLIC_URL")
    if env_url is not None:
        return _validate_http_url(env_url)
    if "pytest" in sys.modules:
        return None
    if _TUNNEL_URL_FILE.is_file():
        try:
            return _validate_http_url(_TUNNEL_URL_FILE.read_text(encoding="utf-8"))
        except OSError:
            return None
    return None


def _webhook_urls(base_url: str | None) -> dict[str, str]:
    if not base_url:
        return {}
    return {
        "telegram": f"{base_url}/webhooks/telegram",
        "slack": f"{base_url}/webhooks/slack",
        "discord": f"{base_url}/webhooks/discord",
    }


async def _probe_tunnel_url(public_url: str | None) -> dict[str, Any]:
    checked_at = datetime.now(timezone.utc).isoformat()
    if not public_url:
        return {
            "configured": False,
            "public_url": None,
            "reachable": False,
            "status_code": None,
            "latency_ms": None,
            "error": "No public tunnel URL configured. Set KREUU_PUBLIC_URL or save one below.",
            "webhook_urls": {},
            "checked_at": checked_at,
        }

    import httpx

    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
            resp = await client.get(f"{public_url}/health")
        latency_ms = round((time.perf_counter() - started) * 1000)
        ok = 200 <= resp.status_code < 300
        return {
            "configured": True,
            "public_url": public_url,
            "reachable": ok,
            "status_code": resp.status_code,
            "latency_ms": latency_ms,
            "error": None if ok else f"HTTP {resp.status_code}",
            "webhook_urls": _webhook_urls(public_url),
            "checked_at": checked_at,
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - started) * 1000)
        return {
            "configured": True,
            "public_url": public_url,
            "reachable": False,
            "status_code": None,
            "latency_ms": latency_ms,
            "error": f"{type(exc).__name__}: {exc}",
            "webhook_urls": _webhook_urls(public_url),
            "checked_at": checked_at,
        }


async def _close_redis_store(store: Any) -> None:
    redis_client = getattr(store, "_redis", None)
    close = getattr(redis_client, "aclose", None)
    if close is not None:
        await close()


def create_app(*, webhook_handler: WebhookHandler | None = None) -> FastAPI:
    """Construct the KREUU FastAPI application with auth, webhooks, and health probes."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        load_env()
        runtime_settings = Settings()
        app.state.settings = runtime_settings
        app.state.webhook_startup_error = None
        app.state.configured_platforms = []
        app.state.dispatch_mode = os.getenv("KREUU_DISPATCH_MODE", "in_process").strip().lower()
        app.state.conversation_store_mode = os.getenv(
            "KREUU_CONVERSATION_STORE", "memory"
        ).strip().lower()

        owned_store: Any = None
        owned_handler: WebhookHandler | None = None

        async with AsyncExitStack() as stack:
            if webhook_handler is not None:
                app.state.webhook_handler = webhook_handler
                router_adapters = getattr(webhook_handler._router, "_adapters", {})
                app.state.configured_platforms = sorted(router_adapters.keys())
            else:
                try:
                    from app.core.ai.router import get_provider
                    from app.core.langgraph.engine import KreuuCore

                    checkpointer: Any = None
                    checkpointer_mode = os.getenv("KREUU_CHECKPOINTER", "memory").strip().lower()
                    if checkpointer_mode == "postgres":
                        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

                        checkpointer = await stack.enter_async_context(
                            AsyncPostgresSaver.from_conn_string(
                                runtime_settings.postgres_psycopg_dsn()
                            )
                        )
                        try:
                            await checkpointer.setup()
                        except Exception as setup_exc:
                            # Multi-worker startup race: another uvicorn worker ran setup() concurrently.
                            if "checkpoint_migrations_pkey" in str(setup_exc) or "already exists" in str(setup_exc):
                                logger.info(
                                    "LangGraph checkpoint tables already initialized by sibling worker."
                                )
                            else:
                                raise
                    elif checkpointer_mode != "memory":
                        raise ValueError(
                            f"Unsupported KREUU_CHECKPOINTER={checkpointer_mode!r}; "
                            "expected 'memory' or 'postgres'"
                        )

                    provider = get_provider()
                    core = KreuuCore(provider=provider, checkpointer=checkpointer)
                    adapters = build_adapters_from_env()
                    owned_store = build_conversation_store_from_env(default="memory")
                    dispatcher = build_dispatcher_from_env()

                    router_service = build_router_service(
                        core=core,
                        adapters=adapters,
                        conversation_store=owned_store,
                    )
                    owned_handler = WebhookHandler(router_service, dispatcher=dispatcher)
                    app.state.webhook_handler = owned_handler
                    app.state.configured_platforms = sorted(adapters.keys())
                    logger.info(
                        "KREUU Connect ready (provider=%s, platforms=%s, store=%s, dispatch=%s, checkpointer=%s)",
                        getattr(provider, "name", "custom"),
                        app.state.configured_platforms,
                        app.state.conversation_store_mode,
                        app.state.dispatch_mode,
                        checkpointer_mode,
                    )
                except Exception as exc:
                    app.state.webhook_handler = None
                    app.state.webhook_startup_error = str(exc)
                    logger.warning(
                        "KREUU Connect webhook handler disabled at startup: %s", exc
                    )

            try:
                yield
            finally:
                if owned_handler is not None:
                    await owned_handler.drain_background()
                if owned_store is not None:
                    await _close_redis_store(owned_store)
                await engine.dispose()

    application = FastAPI(
        title="KREUU API",
        description="AI-powered collaborative communication platform",
        version="1.0.0",
        lifespan=lifespan,
    )

    application.include_router(auth_router)
    application.include_router(organizations_router)
    application.include_router(webhooks_router)
    application.include_router(public_router)

    frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
    if frontend_dir.is_dir():
        application.mount(
            "/app",
            StaticFiles(directory=str(frontend_dir), html=True),
            name="frontend",
        )

    @application.get("/")
    async def home(request: Request):
        accept = request.headers.get("accept", "")
        if frontend_dir.is_dir() and "text/html" in accept.lower():
            return RedirectResponse(url="/app/kreuu-website.html", status_code=302)
        return {
            "message": "Welcome to KREUU",
            "status": "Backend is running",
        }

    @application.get("/health")
    async def health_check(request: Request):
        handler = getattr(request.app.state, "webhook_handler", None)
        return {
            "status": "healthy",
            "service": "KREUU Backend",
            "ai_ready": handler is not None,
            "configured_platforms": getattr(request.app.state, "configured_platforms", []),
            "dispatch_mode": getattr(request.app.state, "dispatch_mode", "in_process"),
            "conversation_store": getattr(
                request.app.state, "conversation_store_mode", "memory"
            ),
            "public_url": _resolve_public_url(),
        }

    @application.get("/health/tunnel")
    async def tunnel_health_check():
        """Probe the configured public HTTPS tunnel URL and return webhook endpoints."""
        return await _probe_tunnel_url(_resolve_public_url())

    @application.post("/health/tunnel")
    async def update_tunnel_url(body: TunnelUrlUpdate):
        """Save a public HTTPS tunnel URL (e.g. Cloudflare/ngrok) and probe it."""
        cleaned = _validate_http_url(body.public_url)
        if not cleaned:
            raise HTTPException(
                status_code=422,
                detail="public_url must be a valid http:// or https:// URL.",
            )
        if "pytest" not in sys.modules:
            _TUNNEL_URL_FILE.write_text(cleaned + "\n", encoding="utf-8")
        return await _probe_tunnel_url(cleaned)

    @application.get("/health/ready")
    async def readiness_check(request: Request) -> JSONResponse:
        checks: dict[str, str] = {}
        ready = True

        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            checks["postgres"] = "ok"
        except Exception as exc:
            checks["postgres"] = f"error: {type(exc).__name__}"
            ready = False

        store_mode = getattr(request.app.state, "conversation_store_mode", "memory")
        dispatch_mode = getattr(request.app.state, "dispatch_mode", "in_process")
        if store_mode == "redis" or dispatch_mode == "celery":
            from app.services.redis_client import create_redis_client

            client = create_redis_client()
            try:
                await client.ping()
                checks["redis"] = "ok"
            except Exception as exc:
                checks["redis"] = f"error: {type(exc).__name__}"
                ready = False
            finally:
                await client.aclose()
        else:
            checks["redis"] = "not_required"

        handler = getattr(request.app.state, "webhook_handler", None)
        checks["ai_core"] = "ok" if handler is not None else "not_configured"

        return JSONResponse(
            status_code=200 if ready else 503,
            content={"status": "ready" if ready else "degraded", "checks": checks},
        )

    return application


app = create_app()
