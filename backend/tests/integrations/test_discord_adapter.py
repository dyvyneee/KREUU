"""Unit tests for the Discord Bot & Interactions adapter."""

import asyncio

import pytest

from app.integrations import DiscordAdapter, FakeHTTPClient
from app.services import (
    HTTPResponse,
    OutboundMessage,
    RateLimitError,
    WebhookVerificationError,
)


def run(coro):
    return asyncio.run(coro)


def test_verify_webhook_uses_ed25519_verifier_and_rejects_bad_headers():
    seen: list[tuple[bytes, bytes, bytes]] = []

    def verifier(pub: bytes, sig: bytes, msg: bytes) -> bool:
        seen.append((pub, sig, msg))
        return sig == bytes.fromhex("ab" * 64)

    adapter = DiscordAdapter(
        bot_token="dc-tok",
        public_key="11" * 32,
        signature_verifier=verifier,
    )

    adapter.verify_webhook(
        headers={"X-Signature-Ed25519": "ab" * 64, "X-Signature-Timestamp": "1700000000"},
        raw_body=b'{"type":1}',
    )
    assert len(seen) == 1
    assert seen[0][2] == b'1700000000{"type":1}'

    with pytest.raises(WebhookVerificationError):
        adapter.verify_webhook(
            headers={"X-Signature-Ed25519": "cd" * 64, "X-Signature-Timestamp": "1700000000"},
            raw_body=b'{"type":1}',
        )

    with pytest.raises(WebhookVerificationError):
        adapter.verify_webhook(
            headers={"X-Signature-Ed25519": "not-hex", "X-Signature-Timestamp": "1700000000"},
            raw_body=b"{}",
        )


def test_parse_ping_interaction_returns_pong():
    adapter = DiscordAdapter(bot_token="dc-tok")
    outcome = adapter.parse_webhook({"type": 1})

    assert outcome.immediate_response == {"type": 1}
    assert outcome.message is None


def test_parse_slash_command_interaction_and_send_followup():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"id": "followup-1"}))
    adapter = DiscordAdapter(bot_token="dc-tok", application_id="app-42", http_client=http)

    interaction = {
        "id": "int-100",
        "type": 2,
        "application_id": "app-42",
        "token": "interaction-tok",
        "guild_id": "900",
        "channel_id": "800",
        "member": {"nick": "Beryl", "user": {"id": "u-7", "username": "beryl_dev", "bot": False}},
        "data": {"name": "kreuu", "options": [{"name": "prompt", "value": "list action items"}]},
    }
    outcome = adapter.parse_webhook(interaction)
    assert outcome.message is not None
    msg = outcome.message
    assert msg.group_id == "900-800"
    assert msg.sender_name == "Beryl"
    assert msg.is_mention is True
    assert msg.text == "list action items"

    receipt = run(
        adapter.send_message(
            OutboundMessage(
                platform="discord",
                group_id=msg.group_id,
                channel_id=msg.channel_id,
                text="Here are the action items.",
                metadata=msg.metadata,
            )
        )
    )
    assert receipt.chunks_sent == 1
    assert http.calls[0].url == "https://discord.com/api/v10/webhooks/app-42/interaction-tok"
    assert "Authorization" not in http.calls[0].headers


def test_parse_message_create_nickname_mention_and_dm():
    adapter = DiscordAdapter(bot_token="dc-tok", bot_user_id="999000")

    guild_msg = {
        "t": "MESSAGE_CREATE",
        "d": {
            "id": "m-1",
            "guild_id": "111",
            "channel_id": "222",
            "content": "<@!999000> what did we decide?",
            "author": {"id": "u-1", "global_name": "Promise", "bot": False},
            "timestamp": "2026-12-03T12:00:00Z",
        },
    }
    outcome = adapter.parse_webhook(guild_msg)
    assert outcome.message is not None
    assert outcome.message.group_id == "111-222"
    assert outcome.message.is_mention is True
    assert outcome.message.text == "what did we decide?"

    dm_msg = {
        "id": "m-2",
        "channel_id": "333",
        "content": "hello in DM",
        "author": {"id": "u-2", "username": "UncleT", "bot": False},
    }
    dm_outcome = adapter.parse_webhook(dm_msg)
    assert dm_outcome.message is not None
    assert dm_outcome.message.group_id == "dm-333"
    assert dm_outcome.message.is_mention is True


def test_send_channel_message_chunks_to_2000_chars_and_handles_429():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"id": "dc-msg-1"}))
    adapter = DiscordAdapter(bot_token="dc-secret", http_client=http)

    long_text = ("discord " * 350).strip()  # ~2800 chars > 2000 limit
    receipt = run(
        adapter.send_message(
            OutboundMessage(
                platform="discord",
                group_id="111-222",
                channel_id="222",
                text=long_text,
                reply_to_message_id="m-1",
            )
        )
    )
    assert receipt.chunks_sent == 2
    assert http.calls[0].url == "https://discord.com/api/v10/channels/222/messages"
    assert http.calls[0].headers["Authorization"] == "Bot dc-secret"
    assert http.calls[0].json["message_reference"]["message_id"] == "m-1"
    assert "message_reference" not in http.calls[1].json
    assert all(len(c.json["content"]) <= 2000 for c in http.calls)

    http_429 = FakeHTTPClient(responses=[HTTPResponse(429, {"retry_after": 1.25})])
    adapter_429 = DiscordAdapter(bot_token="dc-secret", http_client=http_429)
    with pytest.raises(RateLimitError) as exc_info:
        run(
            adapter_429.send_message(
                OutboundMessage(platform="discord", group_id="111-222", channel_id="222", text="hi")
            )
        )
    assert exc_info.value.retry_after == 1.25
