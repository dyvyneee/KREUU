"""Unit tests for the Telegram Bot API adapter."""

import asyncio

import pytest

from app.integrations import FakeHTTPClient, TelegramAdapter
from app.services import (
    DeliveryError,
    HTTPResponse,
    OutboundMessage,
    RateLimitError,
    WebhookVerificationError,
)


def run(coro):
    return asyncio.run(coro)


def test_verify_webhook_accepts_valid_secret_case_insensitively():
    adapter = TelegramAdapter(bot_token="tok", webhook_secret="super-secret")
    adapter.verify_webhook(
        headers={"x-telegram-bot-api-secret-token": "super-secret"},
        raw_body=b"{}",
    )


def test_verify_webhook_rejects_invalid_or_missing_secret():
    adapter = TelegramAdapter(bot_token="tok", webhook_secret="super-secret")

    with pytest.raises(WebhookVerificationError):
        adapter.verify_webhook(headers={}, raw_body=b"{}")

    with pytest.raises(WebhookVerificationError):
        adapter.verify_webhook(
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
            raw_body=b"{}",
        )


def test_parse_negative_supergroup_mention_and_command():
    adapter = TelegramAdapter(bot_token="tok", bot_username="kreuu_bot", bot_id="999")

    update = {
        "update_id": 500,
        "message": {
            "message_id": 77,
            "date": 1700000000,
            "chat": {"id": -1001234567890, "type": "supergroup"},
            "from": {"id": 12, "first_name": "Grace", "last_name": "Hopper", "is_bot": False},
            "text": "/kreuu@kreuu_bot explain LangGraph",
        },
    }
    outcome = adapter.parse_webhook(update)
    assert outcome.message is not None
    msg = outcome.message
    assert msg.platform == "telegram"
    assert msg.group_id == "-1001234567890"
    assert msg.sender_name == "Grace Hopper"
    assert msg.is_mention is True
    assert msg.text == "explain LangGraph"


def test_parse_reply_to_kreuu_triggers_response():
    adapter = TelegramAdapter(bot_token="tok", bot_username="kreuu_bot", bot_id="999")

    update = {
        "update_id": 501,
        "message": {
            "message_id": 78,
            "chat": {"id": -100555, "type": "group"},
            "from": {"id": 12, "first_name": "Ada", "is_bot": False},
            "text": "Can you shorten that?",
            "reply_to_message": {
                "message_id": 76,
                "from": {"id": 999, "username": "kreuu_bot", "is_bot": True},
            },
        },
    }
    outcome = adapter.parse_webhook(update)
    assert outcome.message is not None
    assert outcome.message.is_mention is True


def test_send_message_chunks_long_replies_and_replies_on_first_chunk():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 101}}))
    adapter = TelegramAdapter(bot_token="tok123", http_client=http)

    long_text = ("word " * 1000).strip()  # ~5000 chars > 4096 Telegram limit
    receipt = run(
        adapter.send_message(
            OutboundMessage(
                platform="telegram",
                group_id="-100123",
                channel_id="-100123",
                text=long_text,
                reply_to_message_id="44",
            )
        )
    )

    assert receipt.chunks_sent == 2
    assert len(http.calls) == 2
    assert http.calls[0].url == "https://api.telegram.org/bottok123/sendMessage"
    assert http.calls[0].json["reply_to_message_id"] == 44
    assert "reply_to_message_id" not in http.calls[1].json
    assert all(len(c.json["text"]) <= 4096 for c in http.calls)


def test_send_message_maps_telegram_429_and_500_errors():
    http_429 = FakeHTTPClient(
        responses=[
            HTTPResponse(
                200,
                {"ok": False, "error_code": 429, "description": "Too Many Requests", "parameters": {"retry_after": 3}},
            )
        ]
    )
    adapter_429 = TelegramAdapter(bot_token="tok", http_client=http_429)
    with pytest.raises(RateLimitError) as exc_info:
        run(
            adapter_429.send_message(
                OutboundMessage(platform="telegram", group_id="1", channel_id="1", text="hi")
            )
        )
    assert exc_info.value.retry_after == 3.0

    http_500 = FakeHTTPClient(responses=[HTTPResponse(502, "bad gateway")])
    adapter_500 = TelegramAdapter(bot_token="tok", http_client=http_500)
    with pytest.raises(DeliveryError) as err_500:
        run(
            adapter_500.send_message(
                OutboundMessage(platform="telegram", group_id="1", channel_id="1", text="hi")
            )
        )
    assert err_500.value.retryable is True
