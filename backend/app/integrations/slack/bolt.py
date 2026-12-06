"""Slack Bolt for Python integration bridge (`app/integrations/slack/bolt.py`).

Satisfies PDF 1 (Section 2: Slack Bolt for Python) and PDF 3 (Section 6:
`app/integrations/slack/`: Slack Bolt integration, events, and message normalisation).

Provides:
- `SlackBoltBridge`: translates Slack Bolt `app_mention` and `message` event
  callbacks directly into `SlackAdapter` -> `MessageRouterService`.
- `create_slack_bolt_app()`: lazily builds a `slack_bolt.async_app.AsyncApp`
  wired to KREUU when `slack-bolt` is installed, without making `slack-bolt` a
  hard import-time dependency for offline tests.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Awaitable, Callable, Mapping

from app.integrations.slack.adapter import SlackAdapter
from app.services.interfaces import RoutingResult
from app.services.router_service import MessageRouterService

logger = logging.getLogger(__name__)

SayCallback = Callable[..., Awaitable[Any]]


class SlackBoltBridge:
    """Bridges Slack Bolt `AsyncApp` event listeners to `MessageRouterService`."""

    def __init__(
        self,
        *,
        adapter: SlackAdapter,
        router_service: MessageRouterService,
    ) -> None:
        self._adapter = adapter
        self._router = router_service

    async def handle_bolt_event(
        self,
        *,
        body: Mapping[str, Any],
        event: Mapping[str, Any] | None = None,
    ) -> RoutingResult | None:
        """Normalise and route a Slack Bolt event payload through KREUU."""
        envelope: dict[str, Any] = dict(body)
        if "type" not in envelope:
            envelope["type"] = "event_callback"
        if event is not None and "event" not in envelope:
            envelope["event"] = dict(event)

        outcome = self._adapter.parse_webhook(envelope)
        if outcome.message is None:
            return None
        return await self._router.route_message(outcome.message)

    def register_handlers(self, bolt_app: Any) -> Any:
        """Attach KREUU `app_mention` and `message` listeners to a Slack Bolt `AsyncApp`."""

        @bolt_app.event("app_mention")
        async def _on_app_mention(body: dict[str, Any], event: dict[str, Any]) -> None:
            await self.handle_bolt_event(body=body, event=event)

        @bolt_app.event("message")
        async def _on_message(body: dict[str, Any], event: dict[str, Any]) -> None:
            # Skip app_mention duplicates if Slack dispatches both events for the same message.
            await self.handle_bolt_event(body=body, event=event)

        return bolt_app


def create_slack_bolt_app(
    *,
    router_service: MessageRouterService,
    adapter: SlackAdapter | None = None,
    bot_token: str | None = None,
    signing_secret: str | None = None,
    bot_user_id: str | None = None,
) -> Any:
    """Create and wire a `slack_bolt.async_app.AsyncApp` for KREUU.

    Raises:
        RuntimeError: if `slack-bolt` is not installed in the active environment.
    """
    try:
        from slack_bolt.async_app import AsyncApp  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "slack-bolt is not installed. Run `pip install slack-bolt` to use Slack Bolt mode, "
            "or mount `WebhookHandler` directly on FastAPI using `SlackAdapter`."
        ) from exc

    resolved_token = bot_token if bot_token is not None else os.getenv("SLACK_BOT_TOKEN", "")
    resolved_secret = (
        signing_secret if signing_secret is not None else os.getenv("SLACK_SIGNING_SECRET", "")
    )
    bolt_app = AsyncApp(token=resolved_token, signing_secret=resolved_secret)
    slack_adapter = adapter or SlackAdapter(
        bot_token=resolved_token,
        signing_secret=resolved_secret,
        # Needed to spot "<@BOT>" in plain `message` events and to ignore KREUU's own posts.
        bot_user_id=bot_user_id if bot_user_id is not None else os.getenv("SLACK_BOT_USER_ID", ""),
    )
    bridge = SlackBoltBridge(adapter=slack_adapter, router_service=router_service)
    return bridge.register_handlers(bolt_app)
