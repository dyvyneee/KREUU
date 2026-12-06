# Telegram Adapter (`app/integrations/telegram/`)

- **Webhook secret:** `X-Telegram-Bot-Api-Secret-Token` validated against `TELEGRAM_WEBHOOK_SECRET`.
- **Group ID:** Telegram `chat.id` string (supports negative supergroup IDs such as `-1001234567890`).
- **Triggers:** `@<TELEGRAM_BOT_USERNAME>`, `@KREUU`, `/kreuu`, replies to KREUU messages, or private 1:1 chats.
- **Outbound:** `POST /bot<TOKEN>/sendMessage` with automatic 4096-character chunking and `reply_to_message_id` on the first chunk.
