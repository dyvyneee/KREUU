"""End-to-end tests for the wired FastAPI application (`app.main.create_app`)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.core.ai.router import FakeProvider
from app.core.langgraph.engine import KreuuCore
from app.integrations import FakeHTTPClient, TelegramAdapter, WebhookHandler
from app.main import create_app
from app.services import HTTPResponse, InMemoryConversationStore, MessageRouterService


def _sign_slack(secret: str, body: bytes, timestamp: str | None = None) -> dict[str, str]:
    ts = timestamp or str(int(time.time()))
    basestring = f"v0:{ts}:{body.decode('utf-8')}".encode("utf-8")
    sig = "v0=" + hmac.new(secret.encode("utf-8"), basestring, hashlib.sha256).hexdigest()
    return {
        "X-Slack-Request-Timestamp": ts,
        "X-Slack-Signature": sig,
        "Content-Type": "application/json",
    }


def test_app_exposes_auth_webhooks_and_health_routes():
    app = create_app()
    paths = set(app.openapi()["paths"].keys())
    assert {
        "/",
        "/health",
        "/health/ready",
        "/auth/register",
        "/auth/login",
        "/auth/me",
        "/webhooks/{platform}",
    }.issubset(paths)


def test_lifespan_wires_env_adapters_and_handshakes(monkeypatch):
    nacl_signing = pytest.importorskip("nacl.signing")
    discord_key = nacl_signing.SigningKey.generate()

    monkeypatch.setenv("KREUU_MODEL_PROVIDER", "fake")
    monkeypatch.setenv("KREUU_CONVERSATION_STORE", "memory")
    monkeypatch.setenv("KREUU_DISPATCH_MODE", "in_process")
    monkeypatch.setenv("KREUU_CHECKPOINTER", "memory")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "tg-secret-123")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", "slack-secret-123")
    monkeypatch.setenv("DISCORD_PUBLIC_KEY", discord_key.verify_key.encode().hex())

    with TestClient(create_app()) as client:
        health = client.get("/health")
        assert health.status_code == 200
        body = health.json()
        assert body["status"] == "healthy"
        assert body["ai_ready"] is True
        assert body["configured_platforms"] == ["discord", "slack", "telegram"]
        assert body["dispatch_mode"] == "in_process"
        assert body["conversation_store"] == "memory"

        # Slack url_verification handshake
        slack_body = json.dumps({"type": "url_verification", "challenge": "abc-123"}).encode()
        slack_resp = client.post(
            "/webhooks/slack",
            content=slack_body,
            headers=_sign_slack("slack-secret-123", slack_body),
        )
        assert slack_resp.status_code == 200
        assert slack_resp.json() == {"challenge": "abc-123"}

        # Discord Ed25519 PING handshake
        ts = str(int(time.time()))
        dc_body = json.dumps({"type": 1}).encode()
        sig_hex = discord_key.sign(ts.encode() + dc_body).signature.hex()
        dc_resp = client.post(
            "/webhooks/discord",
            content=dc_body,
            headers={
                "X-Signature-Timestamp": ts,
                "X-Signature-Ed25519": sig_hex,
                "Content-Type": "application/json",
            },
        )
        assert dc_resp.status_code == 200
        assert dc_resp.json() == {"type": 1}

        # Telegram rejects invalid secret
        tg_bad = client.post(
            "/webhooks/telegram",
            content=json.dumps({"update_id": 1}),
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong", "Content-Type": "application/json"},
        )
        assert tg_bad.status_code == 401


def test_app_boots_gracefully_when_ai_key_missing(monkeypatch):
    monkeypatch.setenv("KREUU_MODEL_PROVIDER", "claude")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("KREUU_CHECKPOINTER", "memory")

    with TestClient(create_app()) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["ai_ready"] is False

        resp = client.post("/webhooks/telegram", json={"update_id": 1})
        assert resp.status_code == 503
        assert resp.json()["error"] == "webhook_handler_unavailable"


def test_wired_app_delivers_reply_via_injected_handler():
    fake_http = FakeHTTPClient(
        default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 42}})
    )
    tg = TelegramAdapter(
        bot_token="tg-token",
        bot_username="kreuu_bot",
        webhook_secret="secret-xyz",
        http_client=fake_http,
    )
    provider = FakeProvider(reply_text="Wired and ready!")
    router = MessageRouterService(
        core=KreuuCore(provider=provider),
        adapters={"telegram": tg},
        conversation_store=InMemoryConversationStore(),
    )
    handler = WebhookHandler(router)

    update = {
        "update_id": 1001,
        "message": {
            "message_id": 55,
            "date": 1700000000,
            "chat": {"id": -100999, "type": "supergroup", "title": "Founders"},
            "from": {"id": 7, "is_bot": False, "first_name": "Ada"},
            "text": "@kreuu_bot status check",
        },
    }

    with TestClient(create_app(webhook_handler=handler)) as client:
        resp = client.post(
            "/webhooks/telegram",
            content=json.dumps(update),
            headers={
                "X-Telegram-Bot-Api-Secret-Token": "secret-xyz",
                "Content-Type": "application/json",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "accepted"

    assert len(fake_http.calls) == 1
    assert fake_http.calls[0].json["text"] == "Wired and ready!"


def test_tunnel_health_endpoint_unconfigured_and_validation(monkeypatch):
    monkeypatch.delenv("KREUU_PUBLIC_URL", raising=False)
    monkeypatch.setenv("KREUU_MODEL_PROVIDER", "fake")

    with TestClient(create_app()) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["public_url"] is None

        tunnel = client.get("/health/tunnel")
        assert tunnel.status_code == 200
        body = tunnel.json()
        assert body["configured"] is False
        assert body["reachable"] is False
        assert body["webhook_urls"] == {}

        bad = client.post("/health/tunnel", json={"public_url": "not-a-url"})
        assert bad.status_code == 422


def test_root_redirects_browsers_to_landing_page_and_serves_json_to_api(monkeypatch):
    monkeypatch.setenv("KREUU_MODEL_PROVIDER", "fake")
    with TestClient(create_app()) as client:
        api_resp = client.get("/", headers={"Accept": "application/json"}, follow_redirects=False)
        assert api_resp.status_code == 200
        assert api_resp.json()["message"] == "Welcome to KREUU"

        browser_resp = client.get(
            "/",
            headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
            follow_redirects=False,
        )
        assert browser_resp.status_code == 302
        assert browser_resp.headers["location"] == "/app/kreuu-website.html"
