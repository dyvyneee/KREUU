# Slack Adapter (`app/integrations/slack/`)

- **Webhook verification:** Official Slack `v0=` HMAC-SHA256 signature using `SLACK_SIGNING_SECRET` plus a 300-second replay window.
- **Handshake:** Automatically answers `url_verification` with `{"challenge": ...}`.
- **Group ID:** `<team_id>-<channel_id>`.
- **Triggers:** `app_mention` events, `<@SLACK_BOT_USER_ID>`, `@KREUU`, or direct messages (`channel_type == "im"`).
- **Outbound:** `POST /api/chat.postMessage` threaded on `thread_ts` with 4000-character chunking.
