#!/usr/bin/env python3
import json, os, secrets, subprocess, threading, urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

BOT_TOKEN = os.environ.get("GATE_BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("GATE_WEBHOOK_SECRET", "")
ALLOWED_IDS = set(x.strip() for x in os.environ.get("GATE_ALLOWED_IDS", "").split(",") if x.strip())
NULLCLAW_BIN = "/root/.nullhub/bin/nullclaw-v2026.5.29"
GATE_DIR = "/srv/bzrg/teams/baad/gate"
LOG_FILE = Path("/srv/bzrg/teams/baad/gate/ux.log")
RLM = "\u200f"

def log(msg):
    line = f"{datetime.now(timezone.utc).isoformat()} {msg}\n"
    print(line, end="", flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass

def tg_api(method, payload, timeout=12):
    if not BOT_TOKEN:
        return None
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        log(f"tg_api {method} err: {e}")
        return None

def status_loop(chat_id, stop_event):
    # ارسال وضعیت در حال انتخاب استیکر به محض دریافت پیام و تکرار هر ۴ ثانیه
    tg_api("sendChatAction", {"chat_id": chat_id, "action": "choose_sticker"})
    while not stop_event.wait(4.0):
        tg_api("sendChatAction", {"chat_id": chat_id, "action": "choose_sticker"})

def process_message(chat_id, message_id, text):
    # ۱. ری اکشن فوری روی پیام کاربر در کسری از ثانیه
    if message_id:
        tg_api("setMessageReaction", {
            "chat_id": chat_id,
            "message_id": message_id,
            "reaction": [{"type": "emoji", "emoji": "👀"}],
            "is_big": False,
        })

    stop_ev = threading.Event()
    t = threading.Thread(target=status_loop, args=(chat_id, stop_ev), daemon=True)
    t.start()

    try:
        env = os.environ.copy()
        env["NULLCLAW_HOME"] = GATE_DIR
        env["NULLCLAW_CONFIG"] = f"{GATE_DIR}/config.json"
        cmd = [
            NULLCLAW_BIN, "agent",
            "-m", text,
            "-s", f"tg_{chat_id}",
            "--workspace", f"{GATE_DIR}/workspace",
            "--skill", "ccil-bridge",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=55, env=env, cwd=GATE_DIR)
        out = (res.stdout or "").strip()
        if res.returncode != 0 or not out:
            err_hint = (res.stderr or "مدل پاسخ نداد یا تایم‌اوت شد").strip().splitlines()[-1:]
            reply = f"{RLM}⚠️ هسته gate در دریافت پاسخ از مدل خطا خورد:\n<code>{err_hint[0] if err_hint else 'No output'}</code>"
            tg_api("sendMessage", {"chat_id": chat_id, "text": reply, "parse_mode": "HTML"})
        else:
            tg_api("sendMessage", {"chat_id": chat_id, "text": f"{RLM}{out[:4000]}"})
    except subprocess.TimeoutExpired:
        tg_api("sendMessage", {"chat_id": chat_id, "text": f"{RLM}⏳ پردازش این درخواست بیش از حد طول کشید و متوقف شد."})
    finally:
        stop_ev.set()

class UXHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if urlparse(self.path).path.rstrip("/") in ("", "/health"):
            self._send(200, {"ok": True, "service": "bzrg-gate-ux"})
        else:
            self._send(404, {"ok": False})

    def do_POST(self):
        if urlparse(self.path).path.rstrip("/") != "/tg":
            self._send(404, {"ok": False})
            return
        if WEBHOOK_SECRET:
            got = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
            if not secrets.compare_digest(got, WEBHOOK_SECRET):
                self._send(403, {"ok": False, "error": "bad secret"})
                return
        length = int(self.headers.get("Content-Length") or 0)
        update = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        self._send(200, {"ok": True})

        msg = update.get("message") or {}
        sender_id = str((msg.get("from") or {}).get("id", ""))
        chat_id = (msg.get("chat") or {}).get("id")
        message_id = msg.get("message_id")
        text = (msg.get("text") or "").strip()

        if not chat_id or not text or sender_id not in ALLOWED_IDS:
            return
        threading.Thread(target=process_message, args=(chat_id, message_id, text), daemon=True).start()

if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.77.1", 7201), UXHandler)
    log("bzrg-gate-ux listening on 127.0.77.1:7201")
    server.serve_forever()
