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

STATE_FILE = TEAMHUB_CONFIG.with_name("telegram-bridge-state.json")

API = f"https://api.telegram.org/bot{TOKEN}/"

POLL_INTERVAL = 3
MAX_SEEN = 100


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
        _t.sleep(5)

_TYPING_STATE={"event":None}
_LAST_ACTIVITY = {"t": 0.0}
TYPING_QUIET = 40  # stop typing after this many seconds without new activity

def note_activity():
    import time as _t
    _LAST_ACTIVITY["t"] = _t.time()

def start_typing():
    note_activity()
    ev = _TYPING_STATE["event"]
    if ev is not None:
        ev.set()
    ev = threading.Event()
    _TYPING_STATE["event"] = ev
    t = threading.Thread(target=typing_loop, args=(ev,), daemon=True)
    t.start()

def maybe_stop_typing():
    import time as _t
    if _TYPING_STATE["event"] is not None and (_t.time() - _LAST_ACTIVITY["t"]) > TYPING_QUIET:
        _stop_typing()

def telegram_typing():
    try:
        telegram("sendChatAction", {
            "chat_id": CHAT_ID,
            "action": "typing"
        })
    except Exception:
        log.warning("typing indicator failed")


import tempfile

def document_segments(message):
    out=[]
    for s in message.get("segments", []):
        if s.get("type") in ("document", "file") and (s.get("content-path") or s.get("document_id")):
            out.append(s)
    return out

def segment_file(seg):
    cp = seg.get("content-path")
    if cp and Path(cp).is_file():
        return cp
    doc = seg.get("document_id")
    if doc:
        tmpdir = Path(tempfile.mkdtemp(prefix="bridge-doc-"))
        name = seg.get("filename") or seg.get("content")
        if not isinstance(name, str) or not name: name = "doc"
        out = tmpdir / name
        env = os.environ.copy()
        env["TEAMHUB_CONFIG"] = str(TEAMHUB_CONFIG)
        r = subprocess.run([TH, "docs", "get", doc, "--raw", "-o", str(out)], capture_output=True, text=True, timeout=60, env=env)
        if r.returncode == 0 and out.is_file():
            return str(out)
        raise RuntimeError(r.stderr or r.stdout)
    return None

def telegram_file_send(path, kind=None, caption=""):
    import mimetypes
    mt = mimetypes.guess_type(path)[0] or "application/octet-stream"
    is_image = mt.startswith("image/")
    method = "sendPhoto" if is_image else ("sendAudio" if mt.startswith("audio/") else "sendDocument")
    field = "photo" if method == "sendPhoto" else ("audio" if method == "sendAudio" else "document")
    boundary = b"----bridgeboundary"
    with open(path, "rb") as f:
        data = f.read()
    body = (b"--%s\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n%s\r\n" % (boundary, CHAT_ID.encode())
            + (b"--%s\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n" + caption.encode() + b"\r\n" if caption else b"")
            + (b"--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\nContent-Type: %s\r\n\r\n" % (boundary, field.encode(), Path(path).name.encode(), mt.encode()) + data)
            + b"\r\n--%s--\r\n" % boundary)
    req = urllib.request.Request(API + method, data=body, headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary.decode()})
    last_err = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                res = json.loads(r.read())
            if res.get("ok"):
                log.info("Telegram %s delivered (%s)", method, Path(path).name)
                return res
            last_err = RuntimeError(res); break
        except Exception as e:
            last_err = e
            time.sleep(2 * (attempt + 1))
    raise last_err

def telegram_update_file(msg):
    for key in ("photo", "audio", "voice", "document"):
        items = msg.get(key)
        if not items: continue
        item = items[-1] if isinstance(items, list) else items
        fid = item.get("file_id")
        if not fid: continue
        info = telegram("getFile", {"file_id": fid})
        path = info.get("file_path")
        if not path: return None
        url = "https://api.telegram.org/file/bot%s/%s" % (TOKEN, path)
        tmpdir = Path(tempfile.mkdtemp(prefix="bridge-tg-"))
        out = tmpdir / Path(path).name
        with urllib.request.urlopen(url, timeout=60) as rf:
            out.write_bytes(rf.read())
        return str(out)
    return None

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


def teamhub_send(message, attach=None):
    content = (
        f"[Telegram] {message} "
        f"[@Linger](agent:{AGENT_ID})"
    ).strip()
    args = ["message","send","--content", content,"--json"]
    if attach: args += ["--attach", str(attach)]
    run_th(args)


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
    maybe_stop_typing()
    updates = telegram("getUpdates", {
        "offset": state["offset"],
        "timeout": 10,
        "allowed_updates": json.dumps(["message"])
    })

    for update in updates:

        msg = update.get("message", {})
        chat = msg.get("chat", {})

        text = msg.get("text") or msg.get("caption", "")

        if str(chat.get("id")) == str(CHAT_ID) and not text.startswith("/start"):
            attach = None
            has_file = any(msg.get(k) for k in ("photo", "audio", "voice", "document", "video"))
            try:
                attach = telegram_update_file(msg)
            except Exception as e:
                log.warning("telegram file download failed: %s", e)
            if has_file and not attach:
                log.warning("telegram: no downloadable file for message (keys=%s)", [k for k in msg if k != "message_id"][:12])
            if has_file or text:
                teamhub_send(text or "(attachment)", attach=attach)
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
    maybe_stop_typing()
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

        # Agent activity keeps typing on; stop happens via quiet window.
        if msg.get("author_actor_id") == AGENT_ID:
            start_typing()

        # Forward everything except the human's own messages.
        if msg.get("author_actor_id") == USER_ID:
            state["seen"].append(mid)
            seen.add(mid)
            state["seen"] = state["seen"][-MAX_SEEN:]
            save_state()
            continue
        body = message_text(msg)
        docs = document_segments(msg)

        if body.startswith("[Telegram]"):
            state["seen"].append(mid); seen.add(mid)
            state["seen"] = state["seen"][-MAX_SEEN:]; save_state()
            continue
        if docs:
            for i, s in enumerate(docs):
                try:
                    f = segment_file(s)
                    if f:
                        cap = (f"{author}:\n{body}" if body and i == 0 else "")
                        telegram_file_send(f, caption=cap)
                except Exception as e:
                    log.warning("document forward failed: %s", e)
            log.info("TeamHub -> Telegram: docs (+%d)", len(docs))
        elif body:
            telegram_send(f"{author}:\n{body}")

        if msg.get("author_actor_id") == AGENT_ID:
            _stop_typing()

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
