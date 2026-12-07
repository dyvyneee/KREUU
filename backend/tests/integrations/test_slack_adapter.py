"""Unit tests for the Slack Events API adapter."""

import asyncio
import hashlib
import hmac

import pytest

from app.integrations import FakeHTTPClient, SlackAdapter
from app.services import (
    HTTPResponse,
    OutboundMessage,
    RateLimitError,
    WebhookVerificationError,
)


def run(coro):
    return asyncio.run(coro)


def _sign(secret: str, ts: int, body: bytes) -> dict[str, str]:
    digest = hmac.new(
        secret.encode("utf-8"),
        f"v0:{ts}:".encode("utf-8") + body,
        hashlib.sha256,
    ).hexdigest()
    return {
        "X-Slack-Request-Timestamp": str(ts),
        "X-Slack-Signature": f"v0={digest}",
    }


def test_verify_webhook_accepts_valid_hmac_and_rejects_replay_or_tampering():
    adapter = SlackAdapter(
        bot_token="xoxb-1",
        signing_secret="secret-xyz",
        clock=lambda: 1700000100.0,
    )
    body = b'{"type":"event_callback"}'

    # Valid signature within 5-minute drift
    adapter.verify_webhook(headers=_sign("secret-xyz", 1700000050, body), raw_body=body)

    # Tampered body fails
    with pytest.raises(WebhookVerificationError):
        adapter.verify_webhook(
            headers=_sign("secret-xyz", 1700000050, body),
            raw_body=b'{"type":"tampered"}',
        )

    # Replay timestamp (> 300s old) fails
    with pytest.raises(WebhookVerificationError):
        adapter.verify_webhook(
            headers=_sign("secret-xyz", 1699999000, body),
            raw_body=body,
        )


def test_parse_url_verification_challenge():
    adapter = SlackAdapter(bot_token="xoxb-1", signing_secret="s")
    outcome = adapter.parse_webhook({"type": "url_verification", "challenge": "abc-123"})

    assert outcome.immediate_response == {"challenge": "abc-123"}
    assert outcome.message is None


def test_parse_app_mention_builds_team_channel_group_id_and_strips_mention():
    adapter = SlackAdapter(bot_token="xoxb-1", signing_secret="s", bot_user_id="U99BOT")

    payload = {
        "type": "event_callback",
        "team_id": "T01TEAM",
        "event_id": "Ev01",
        "event": {
            "type": "app_mention",
            "user": "U01ADA",
            "channel": "C02ENG",
            "text": "<@U99BOT> summarise the sprint",
            "ts": "1700000010.000200",
            "thread_ts": "1700000001.000100",
        },
    }

    outcome = adapter.parse_webhook(payload)
    assert outcome.message is not None
    msg = outcome.message
    assert msg.group_id == "T01TEAM-C02ENG"
    assert msg.channel_id == "C02ENG"
    assert msg.is_mention is True
    assert msg.text == "summarise the sprint"
    assert msg.reply_to_message_id == "1700000001.000100"


def test_parse_ignores_bot_message_subtype():
    adapter = SlackAdapter(bot_token="xoxb-1", signing_secret="s", bot_user_id="U99BOT")

    payload = {
        "type": "event_callback",
        "team_id": "T01TEAM",
        "event": {
            "type": "message",
            "subtype": "bot_message",
            "bot_id": "B01",
            "channel": "C02ENG",
            "text": "automated notice",
            "ts": "1700000011.000100",
        },
    }

    outcome = adapter.parse_webhook(payload)
    assert outcome.message is None


def test_send_message_posts_threaded_chunks_and_handles_rate_limit():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "ts": "1700000020.000100"}))
    adapter = SlackAdapter(bot_token="xoxb-live", http_client=http)

    long_text = ("slack " * 800).strip()  # ~4800 chars > 4000 limit
    receipt = run(
        adapter.send_message(
            OutboundMessage(
                platform="slack",
                group_id="T1-C1",
                channel_id="C1",
                text=long_text,
                reply_to_message_id="1700000001.000100",
                metadata={"thread_ts": "1700000001.000100"},
            )
        )
    )

    assert receipt.chunks_sent == 2
    assert http.calls[0].headers["Authorization"] == "Bearer xoxb-live"
    assert http.calls[0].json["thread_ts"] == "1700000001.000100"
    assert all(len(c.json["text"]) <= 4000 for c in http.calls)

    http_rl = FakeHTTPClient(
        responses=[HTTPResponse(200, {"ok": False, "error": "ratelimited"}, headers={"Retry-After": "4"})]
    )
    adapter_rl = SlackAdapter(bot_token="xoxb-live", http_client=http_rl)
    with pytest.raises(RateLimitError) as exc_info:
        run(
            adapter_rl.send_message(
                OutboundMessage(platform="slack", group_id="T1-C1", channel_id="C1", text="hi")
            )
        )
    assert exc_info.value.retry_after == 4.0
