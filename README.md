# linger_telegram_bridge

Keeps Telegram (one bot chat) in sync with a TeamHub collaboration room. Two loops run in one process:
- Telegram → TeamHub: polls getUpdates, forwards new text as a mention of the agent, waking it. Update offset persisted so restarts don't lose messages.
- TeamHub → Telegram: reads new room messages, skips the human's own messages and echoes of [Telegram] forwards, sends everything else (best-effort typing indicator first).
- Typing indicator: fires sendChatAction every ~6s for up to 90s in a background daemon thread per Telegram wake.

## Setup
1. Copy `telegram-bridge.json` (example, all values are `AAAA` placeholders) to the path the script reads by default: `~/.config/teamhub/telegram-bridge.json`, or set env var `TEAMHUB_CONFIG` ... script config is read from that fixed path, not the example copy. Fill in: `profiles.runtime` (url, tenant_id, agent_id, token_file, scope.room id) and `telegram.bot_token` / `chat_id`.
2. Env overrides still possible: `TG_BOT_TOKEN`, `TG_CHAT_ID`, `TEAMHUB_ROOM_ID`; others come from the file.
3. Run: `python3 telegram-linger-bridge.py` or a managed service:
   `linger-computer daemon service start telegram-bridge -- python3 telegram-linger-bridge.py`
4. One poller only (two instances conflict with 409 Conflict). Stop/start the service to apply edits.
5. The TeamHub CLI is found via `TEAMHUB_CLI` env var (or glob under ~/.local/share/linger/computers/*/cli/teamhub); it must exist and be executable.

## State file
Runtime state (getUpdates offset, seen message ids, baseline flag) lives next to the config as `telegram-bridge-state.json` in `~/.config/teamhub/`. It persists across restarts so Telegram updates and room messages are not re-sent. Deleting it resets the bridge baseline (old room messages will be skipped by fresh offset on next start).

## Notes
- Forwards text only — images/documents are sent directly via the Telegram API.
- The example json is never used by the script as-is; only the real config at ~/.config/teamhub/telegram-bridge.json drives the run.
