#!/usr/bin/env python3

import os
import sys
import json
import time
import logging
import urllib.request
import urllib.parse
import subprocess
import threading

from pathlib import Path


# ============================================================
# CONFIGURATION
# ============================================================

TEAMHUB_CONFIG = Path.home() / ".config/teamhub/telegram-bridge.json"

def load_auth():
    cfg = json.loads(TEAMHUB_CONFIG.read_text())
    tg = cfg.get("telegram", {})
    token = os.environ.get("TG_BOT_TOKEN") or tg.get("bot_token") or ""
    chat = os.environ.get("TG_CHAT_ID") or str(tg.get("chat_id", ""))
    room_id = cfg.get("profiles", {}).get(cfg.get("default_profile", ""), {}).get("scope", {}).get("id") or os.environ.get("TEAMHUB_ROOM_ID", "")
    return token, chat, room_id

TOKEN, CHAT_ID, _CFG_ROOM = load_auth()

def _find_cli():
    if os.getenv("TEAMHUB_CLI"):
        return os.getenv("TEAMHUB_CLI")
    base = Path.home() / ".local/share/linger/computers/local-3000"
    for p in base.rglob("*/cli/teamhub"):
        if os.access(p, os.X_OK):
            return str(p)
    raise SystemExit("ERROR: TeamHub CLI not found")

TH = _find_cli()

ROOM = f"room:{_CFG_ROOM or os.environ.get('TEAMHUB_ROOM', "")}"

# Agent actor to wake in the room when a Telegram message arrives.
BRIDGE_BOT_ID = os.environ.get(
    "TEAMHUB_BRIDGE_BOT_ID",
    "actor_61e0f32cebf8c0973bf8f9d83ad527cf"
)
AGENT_ID = os.environ.get(
    "TEAMHUB_AGENT_ID",
    "actor_anotherme_56cff64a85bb403482911c576c8092e9"
)
USER_ID = os.environ.get(
    "TEAMHUB_USER_ID",
    "actor_e98f984e450004c217955da7c2deae73"
)

STATE_FILE = (
    Path.home() /
    ".telegram-teamhub-state.json"
)

API = f"https://api.telegram.org/bot{TOKEN}/"

POLL_INTERVAL = 3
MAX_SEEN = 1000


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("telegram-bridge")


# ============================================================
# VALIDATION
# ============================================================

if not TOKEN:
    sys.exit("ERROR: TG_BOT_TOKEN is not set")

if not CHAT_ID:
    sys.exit("ERROR: TG_CHAT_ID is not set")

if not TEAMHUB_CONFIG.is_file():
    sys.exit(
        f"ERROR: TeamHub config missing: {TEAMHUB_CONFIG}"
    )


# ============================================================
# STATE
# ============================================================

def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            log.warning("Invalid state file; starting fresh")

    return {
        "offset": 0,
        "seen": [],
        "initialized": False
    }


state = load_state()


def save_state():
    tmp = STATE_FILE.with_suffix(".tmp")

    tmp.write_text(json.dumps(state))
    tmp.chmod(0o600)
    tmp.replace(STATE_FILE)


# ============================================================
# TELEGRAM API
# ============================================================

def telegram(method, data=None):

    body = urllib.parse.urlencode(
        data or {}
    ).encode()

    req = urllib.request.Request(
        API + method,
        data=body
    )

    with urllib.request.urlopen(req, timeout=35) as response:
        result = json.loads(response.read())

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram API error: {result}"
        )

    return result["result"]


def typing_loop(stop_event, max_seconds=90):
    import time as _t
    start = _t.time()
    while not stop_event.is_set() and _t.time() - start < max_seconds:
        telegram_typing()
        _t.sleep(6)

_TYPING_STATE={"event":None}

def start_typing():
    if _TYPING_STATE["event"] is not None:
        _TYPING_STATE["event"].set()
    ev=threading.Event()
    _TYPING_STATE["event"]=ev
    t=threading.Thread(target=typing_loop,args=(ev,),daemon=True)
    t.start()

def telegram_typing():
    try:
        telegram("sendChatAction", {
            "chat_id": CHAT_ID,
            "action": "typing"
        })
    except Exception:
        log.warning("typing indicator failed")


def _stop_typing():
    ev=_TYPING_STATE.get("event")
    if ev is not None:
        ev.set()
        _TYPING_STATE["event"]=None


def telegram_send(message):

    telegram_typing()

    # Telegram message limit: 4096 characters.
    for i in range(0, len(message), 4000):

        telegram("sendMessage", {
            "chat_id": CHAT_ID,
            "text": message[i:i + 4000]
        })


# ============================================================
# TEAMHUB CLI
# ============================================================

def run_th(args):

    env = os.environ.copy()

    # Always use the dedicated Chat by app configuration.
    env["TEAMHUB_CONFIG"] = str(TEAMHUB_CONFIG)

    result = subprocess.run(
        [TH] + args,
        capture_output=True,
        text=True,
        timeout=30,
        env=env
    )

    if result.returncode != 0:
        raise RuntimeError(
            result.stderr.strip() or result.stdout
        )

    return result.stdout


def teamhub_send(message):

    # The CLI's positional target argument is rejected.
    # The dedicated config determines the destination room.
    content = (
        f"[Telegram] {message} "
        
        f"[@Linger](agent:{AGENT_ID})"
    )

    run_th([
        "message",
        "send",
        "--content",
        content,
        "--json"
    ])


def teamhub_read():

    result = run_th([
        "message",
        "read",
        "--inbox",
        ROOM,
        "--limit",
        "100",
        "--json"
    ])

    return json.loads(result).get("messages", [])


# ============================================================
# MESSAGE EXTRACTION
# ============================================================

def message_text(message):

    body = message.get("body", "")

    if body:
        return body

    return "\n".join(
        segment.get("content", "")
        for segment in message.get("segments", [])
        if segment.get("type") == "text"
    )


# ============================================================
# TELEGRAM -> TEAMHUB
# ============================================================

def poll_telegram():

    updates = telegram("getUpdates", {
        "offset": state["offset"],
        "timeout": 10,
        "allowed_updates": json.dumps(["message"])
    })

    for update in updates:

        msg = update.get("message", {})
        chat = msg.get("chat", {})

        text = msg.get("text", "")

        if (
            str(chat.get("id")) == str(CHAT_ID)
            and text
            and not text.startswith("/start")
        ):
            teamhub_send(text)
            start_typing()

            log.info(
                "Telegram -> TeamHub: %s",
                text[:100]
            )

        # Only acknowledge an update after forwarding succeeds.
        state["offset"] = update["update_id"] + 1
        save_state()


# ============================================================
# TEAMHUB -> TELEGRAM
# ============================================================

def poll_teamhub():

    messages = teamhub_read()

    # Initial baseline: don't send old room history to Telegram.
    if not state["initialized"]:

        state["seen"] = [
            m["message_id"]
            for m in messages
            if m.get("message_id")
        ]

        state["initialized"] = True

        save_state()

        log.info(
            "TeamHub baseline established: %d messages",
            len(state["seen"])
        )

        return

    seen = set(state["seen"])

    # Process oldest messages first.
    messages.sort(
        key=lambda m: m.get("created_at", "")
    )

    for msg in messages:

        mid = msg.get("message_id")

        if not mid or mid in seen:
            continue

        author = msg.get("author", "TeamHub")

        # Forward everything except the human's own messages.
        if msg.get("author_actor_id") == USER_ID:
            state["seen"].append(mid)
            seen.add(mid)
            state["seen"] = state["seen"][-MAX_SEEN:]
            save_state()
            continue
        body = message_text(msg)

        # Avoid forwarding our own Telegram messages back.
        if body and not body.startswith("[Telegram]"):

            telegram_send(
                f"{author}:\n{body}"
            )

            log.info(
                "TeamHub -> Telegram: %s",
                body[:100]
            )

        state["seen"].append(mid)
        seen.add(mid)

        state["seen"] = state["seen"][-MAX_SEEN:]

        save_state()


# ============================================================
# MAIN LOOP
# ============================================================

def main():

    log.info("Telegram <-> TeamHub bridge started")
    log.info("Telegram chat: %s", CHAT_ID)
    log.info("TeamHub room: %s", ROOM)
    log.info("TeamHub config: %s", TEAMHUB_CONFIG)

    while True:

        try:
            poll_telegram()
            poll_teamhub()

        except KeyboardInterrupt:
            log.info("Bridge stopped")
            break

        except Exception:
            log.exception("Bridge error")
            time.sleep(5)


if __name__ == "__main__":
    main()
