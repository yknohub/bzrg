# codr0 Bridge Skill (Outbox Mode)

Do NOT send messages directly to Telegram bots or chats and do NOT call `telegram_send`. Write outputs to dedicated paths on disk so NullHub and Muse consume them independently.

## Output Paths
- NullHub output: `/srv/muse-team/nullclaw-out/nullhub/<update_id>.json`
- Telegram outbox payload: `/srv/muse-team/nullclaw-out/telegram/<update_id>.json`
- Muse-readable Telegram copy: `/srv/muse-team/agents/codr0/queue/outbox/telegram/<update_id>.json`

## Rules
1. Read pending items via `queue_read` on `http://127.0.77.1:7100/mcp/`.
2. Use your built-in `Bash` tool for local server, file, git, and diagnostic work.
3. Write structured JSON output for NullHub to `/srv/muse-team/nullclaw-out/nullhub/<update_id>.json`.
4. Write the Telegram JSON payload (`source`, `chat_id`, `sender_id`, `update_id`, `reply_text`, `created_at`) to BOTH `/srv/muse-team/nullclaw-out/telegram/<update_id>.json` AND `/srv/muse-team/agents/codr0/queue/outbox/telegram/<update_id>.json`.
5. Never call `telegram_send`, never mark items answered in the queue, and never print tokens or secrets.
