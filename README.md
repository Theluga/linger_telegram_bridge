# linger_telegram_bridge

Bridges Telegram (one bot chat) and a TeamHub collaboration room both ways. Two loops run in one Python process:
- **Telegram → TeamHub**: polls `getUpdates`, downloads any attached photo/audio/document (via `getFile`) and forwards it as the agent's mention message with an attachment (`--attach`). Offset persisted so nothing is lost on restart.
- **TeamHub → Telegram**: reads new room messages, skips the human's own ones and echoes of `[Telegram]` forwards, sends text plus any document segments (via `sendPhoto`/`sendAudio`/`sendDocument`) with a best-effort typing indicator first.

Typing indicator: fires `sendChatAction` every ~6s for up to 90s in a background daemon thread per Telegram wake (restarted each arrival; no stop-on-forward).

## Zero to running
1. Install the TeamHub CLI and confirm it is on PATH/executable. The script finds it via `TEAMHUB_CLI` env var, or by globing `~/.local/share/linger/computers/*/cli/teamhub` (set `TEAMHUB_CLI` explicitly if not found).
2. Copy the example `telegram-bridge.json` to `~/.config/teamhub/telegram-bridge.json` and fill in real values:
   - `profiles.runtime`: url (localhost), tenant_id, agent_id (the runtime identity), token_file (credential path), scope room id.
   - `telegram`: bot_token and chat_id for the target group chat.
3. Check the room in that config is the intended one and the CLI can read it (e.g. `teamhub message read --inbox room:<id> --limit 5`).
4. Run it: `python3 telegram-linger-bridge.py`, or as a managed service:
   `linger-computer daemon service start telegram-bridge -- python3 telegram-linger-bridge.py`
5. Stop/start the service to apply script edits (one poller only — two instances get 409 Conflict).
6. State: `~/.config/teamhub/telegram-bridge-state.json` holds offset/seen ids/baseline; delete it to reset.

## Config / secrets
- No tokens in the repo (placeholders AAAA). Real values stay in the untracked config file under `~/.config/teamhub/`.
- Env overrides: `TG_BOT_TOKEN`, `TG_CHAT_ID`, `TEAMHUB_ROOM_ID`; everything else comes from the json.
- Keep `telegram-bridge.json` and its state file out of version control.

## Notes
- Files and images are forwarded both ways: room messages with document segments attach to the Telegram message; Telegram photos/audio/voice/documents download via `getFile` and post back to the room as an attachment.

![img](linger_telegram.png)
