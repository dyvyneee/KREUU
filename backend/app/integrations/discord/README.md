# Discord Adapter (`app/integrations/discord/`)

- **Webhook verification:** Ed25519 signature over `X-Signature-Timestamp + raw_body` using `DISCORD_PUBLIC_KEY` (via `PyNaCl`, `cryptography`, or custom verifier).
- **Handshake:** Answers Interaction `type == 1` (`PING`) with `{"type": 1}` (`PONG`).
- **Group ID:** `<guild_id>-<channel_id>` (or `dm-<channel_id>` for DMs).
- **Triggers:** Slash commands (`APPLICATION_COMMAND`), `<@BOT_ID>` / `<@!BOT_ID>` mentions, `mentions` array, replies to KREUU, `@KREUU`, or DMs.
- **Outbound:** Interaction Followup webhook (`/webhooks/{app_id}/{token}`) or Channel Messages REST API (`/channels/{channel_id}/messages`), chunked to 2000 characters.
