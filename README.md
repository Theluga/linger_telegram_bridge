# linger_telegram_bridge

A small bridge that keeps a Telegram bot chat in sync with a TeamHub collaboration room (the "Chat by app" room, i.e. the app/agent-facing chat). One process runs two poll loops:

- **Telegram → TeamHub**: polls `getUpdates` every 3 s, forwards any new text message as a mention of the agent in the target room, tagged to the bridge bot (waking it up). The last processed update offset is persisted locally so nothing is lost on restart.
- **TeamHub → Telegram**: reads new room messages, skips the human's own messages and echoes of Telegram forwards, and sends everything else via `sendMessage`, with a best-effort typing indicator first (`sendChatAction` fired repeatedly in a background daemon thread for up to ~90 s per wake, stopped on the next send).

It is a **place_holder agent bridge**: it does not reason or answer by itself. It just relays messages between Telegram and TeamHub so the configured agent can be typed-into from Telegram and replies flow back out. The trade-off is that the room's full traffic (all agents/humans) mirrors into a single Telegram chat, and there is no filtering beyond text-only forwarding, one direction of acknowledgment, and skipping messages authored by the configured human user.

## How it works (data flow)

1. `poll_telegram()` calls Telegram `getUpdates` with the persisted offset (long-polling, timeout 10 s). For each update whose chat matches `CHAT_ID` and that has text not starting with `/start`, it runs `teamhub message send --content "[Telegram] <text> [@Telegram Bridge Bot](agent:...) [@Linger](agent:...)" --json`, then starts the typing-indicator thread. The update offset is advanced and saved only after forwarding succeeds, so a failed forward is retried next loop.
2. `poll_teamhub()` reads the room inbox (`message read --inbox room:<id> --limit 100 --json`). On first run it snapshots all existing messages as "seen" and sends nothing (baseline). On subsequent runs, for each unseen message not authored by `USER_ID`, it skips bodies starting with `[Telegram]` (echoes of our own forwards) and sends the rest to Telegram as `{author}:\n{body}` (chunked at 4000 chars; Telegram's limit is 4096). Seen ids are capped at 1000.
3. Both loops share one process, one state file, and one typing thread. State lives in `~/.telegram-teamhub-state.json` (offset + seen list), written atomically with 0600 perms. The TeamHub CLI is invoked via subprocess with `TEAMHUB_CONFIG=<TEAMHUB_CONFIG>` so the dedicated config drives where messages go — the CLI's positional target argument is intentionally not used.

Typing indicator: `start_typing()` spawns a daemon thread that calls `sendChatAction(chat_id, "typing")` every 6 s for up to 90 s; each new wake stops the previous thread and starts a fresh one; any send also calls `telegram_typing()` once immediately.

## Setup

1. Create a TeamHub bot config scoped to the target room (template below) and copy it to `~/.config/teamhub/telegram-bridge.json`, replacing `tenant_id`, `agent_id`, `token_file` and room id with real values.
2. Set the Telegram bot credentials: export `TG_BOT_TOKEN` (or edit `TOKEN` in the script) and `TG_CHAT_ID` (or edit `CHAT_ID`). Optional overrides: `TEAMHUB_CLI`, `TEAMHUB_BRIDGE_BOT_ID`, `TEAMHUB_AGENT_ID`, `TEAMHUB_USER_ID`.
3. Run one instance only — two pollers on the same bot get `409 Conflict`:
   `python3 telegram-linger-bridge.py`
   or via a managed service, e.g. `linger-computer daemon service start telegram-bridge -- python3 telegram-linger-bridge.py`.
4. After editing the script, stop/start the service to apply changes.

## Config template (`telegram-bridge.json`)

```json
{"version":1,"default_profile":"runtime","profiles":{"runtime":{"url":"http://localhost:3000","tenant_id":"AAAA","agent_id":"AAAA","token_file":"AAAA","scope":{"kind":"room","id":"AAAA"}}}}
```

## Known limits / trade-offs

- Text only: Telegram forwards are text messages; images/documents must be sent via the Telegram API directly. TeamHub message bodies are extracted from `body` or text segments only.
- No filtering inbound: any text in the chat is forwarded, including bot-to-bot traffic other than our own echoes (`[Telegram]` prefix) and the human's own messages (by `TEAMHUB_USER_ID`).
- One long-poll instance per bot; state file is local and not shared between instances.
- Baseline: on first run, existing room history is never pushed to Telegram (seen ids are recorded without sending).
- The bridge bot joins rooms as a bare agent — it has no separate direct conversation or inbox of its own.

## From zero: full setup walkthrough

1. **Telegram bot**: message @BotFather on Telegram, send `/newbot`, get the bot token. Create a private chat (or group) with your bot and note its chat id via `getUpdates` or the Telegram API (`https://api.telegram.org/bot<TOKEN>/getUpdates`).
2. **TeamHub bot config**: create a scoped bot config for the target room, copy it to `~/.config/teamhub/telegram-bridge.json` with real `tenant_id` / `agent_id` / `token_file` / room id (template above). This config is what makes the bridge's CLI calls land in the right room — the script never passes a positional target; it always sets `TEAMHUB_CONFIG` to this file.
3. **Identifiers (change these for your use case)**:
   - `ROOM_ID` (hardcoded constant): which TeamHub room is polled/forwarded. Edit the constant in `telegram-linger-bridge.py`.
   - `BRIDGE_BOT_ID` (`TEAMHUB_BRIDGE_BOT_ID` env var): the agent actor that gets tagged as "[Telegram Bridge Bot]" in forwards. Default: hardcoded placeholder-ish id; set via env for your room.
   - `AGENT_ID` (`TEAMHUB_AGENT_ID`): the agent mentioned as "[@Linger]" in forwards — typically the Linger agent that replies.
   - `USER_ID` (`TEAMHUB_USER_ID`): the human actor whose own messages are skipped on TeamHub → Telegram forwarding. Default matches the current Sponsor; set to your user id or self-messages will be echoed back.
   - `TOKEN` / `CHAT_ID` (`TG_BOT_TOKEN` / `TG_CHAT_ID`): Telegram credentials.
   - `TEAMHUB_CLI` (env var): path to the teamhub CLI; auto-discovered under `~/.local/share/linger/computers/local-3000` if unset.
4. **Run**: one process only — `python3 telegram-linger-bridge.py` or the managed service. Two pollers on the same bot cause 409 Conflict.
5. **Verify**: send a Telegram message; it should appear in the room tagged to the bridge bot with typing indicator. Reply from the agent in the room; it should appear in the Telegram chat, minus your own messages.

![Linger_Telegram](linger_telegram.png)