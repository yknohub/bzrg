#!/usr/bin/env python3
import sys
sys.path.insert(0, '/srv/bzrg/pyvd')
import json, os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from funcs.db import get_db, get_agent_brain, set_agent_brain
from funcs.gate_eval import evaluate_request
from funcs.route_gate import select_backend, toggle_route
from funcs.webhook import handle_webhook

SECRET = os.environ.get("UAC_WEBHOOK_SECRET", "")

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        if path in ("", "/health"):
            self._send(200, {"ok": True, "service": "bzrg-uac"}); return
        if path == "/uac/export":
            qs = parse_qs(parsed.query)
            fname = Path(str(qs.get("f", [""])[0])).name
            try:
                exp = int(qs.get("exp", ["0"])[0])
            except Exception:
                exp = 0
            sig = str(qs.get("sig", [""])[0])
            from session_hub import verify_export_url, EXPORT_DIR
            if not fname or not verify_export_url(fname, exp, sig):
                self._send(403, {"ok": False, "error": "invalid_or_expired_signature"}); return
            fpath = EXPORT_DIR / fname
            if not fpath.exists() or not fpath.is_file():
                self._send(404, {"ok": False, "error": "not_found"}); return
            raw_b = fpath.read_bytes()
            ctype = "text/html; charset=utf-8" if fname.endswith(".html") else ("text/markdown; charset=utf-8" if fname.endswith(".md") else "application/octet-stream")
            self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(raw_b))); self.end_headers(); self.wfile.write(raw_b); return
        if path == "/uac/brain":
            qs = parse_qs(parsed.query)
            ag = str(qs.get("agent", ["codr"])[0]).strip().lower()
            self._send(200, {"ok": True, "agent": ag, "brain": get_agent_brain(ag)}); return
        if path == "/uac/notifications":
            qs = parse_qs(parsed.query)
            cat = qs.get("category", ["all"])[0]
            limit = min(50, int(qs.get("limit", ["20"])[0]))
            conn = get_db()
            if cat in ("approval", "info_report"):
                rows = conn.execute("SELECT * FROM notifications WHERE category=? ORDER BY ts DESC LIMIT ?", (cat, limit)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM notifications ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
            conn.close()
            self._send(200, {"ok": True, "items": [dict(r) for r in rows]}); return
        self._send(404, {"ok": False})
    def do_POST(self):
        try:
            ln = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(ln).decode("utf-8") if ln else ""
            body = json.loads(raw) if raw else {}
        except Exception as e:
            self._send(400, {"ok": False, "error": f"invalid_json: {e}"})
            return
        path = urlparse(self.path).path.rstrip("/")
        if path in ("/uac/gate", "/api/v1/gate"): self._send(200, evaluate_request(body)); return
        if path == "/uac/brain":
            ag = str(body.get("agent", "codr")).strip().lower()
            br = set_agent_brain(ag, str(body.get("brain", "9router")))
            self._send(200, {"ok": True, "agent": ag, "brain": br}); return
        if path == "/uac/decide": self._send(200, select_backend(str(body.get("agent", "codr")), str(body.get("preferred", "")))); return
        if path == "/uac/switch":
            target_r = str(body.get("route", ""))
            for r in (["9router"] + [f"mcpv{i}" for i in range(1, 16)]):
                toggle_route(r, 1 if r == target_r else 0)
            self._send(200, {"ok": True, "active": select_backend()}); return
        if path == "/uac/request":
            from funcs.tg_card import create_request
            from funcs.tg_client import ADMIN_ID, tg_call
            from dav.funcs.advise import get_advice
            rec, text, kb = create_request(body, get_advice)
            if text:
                tg_call("sendMessage", {"chat_id": ADMIN_ID, "text": text, "parse_mode": "HTML", "reply_markup": kb})
            self._send(200, {"ok": True, "decision": rec}); return
        if path == "/uac/notify":
            from funcs.tg_card import create_info_notification
            from funcs.tg_client import ADMIN_ID, tg_call
            from dav.funcs.advise import get_advice
            rec, text = create_info_notification(body, get_advice)
            if body.get("send_telegram", True):
                _ntf_payload = {"chat_id": ADMIN_ID, "text": text, "parse_mode": "HTML", "disable_notification": rec.get("silent", False)}
                if body.get("reply_markup"):
                    _ntf_payload["reply_markup"] = body["reply_markup"]
                tg_call("sendMessage", _ntf_payload)
            self._send(200, {"ok": True, "notification": rec}); return
        if path == "/uac/webhook":
            if SECRET and self.headers.get("X-Telegram-Bot-Api-Secret-Token", "") != SECRET:
                self._send(403, {"ok": False}); return
            try:
                handle_webhook(body)
                self._send(200, {"ok": True})
            except Exception as e:
                import traceback
                from datetime import datetime, timezone
                err_rec = {"ts": datetime.now(timezone.utc).isoformat(), "level": "ERROR", "component": "uac_webhook", "error": str(e), "tb": traceback.format_exc()[-600:]}
                try:
                    with open("/srv/bzrg/teams/atsh/uac/uac_errors.jsonl", "a", encoding="utf-8") as ef:
                        ef.write(json.dumps(err_rec, ensure_ascii=False) + "\n")
                    from funcs.tg_card import log_notification
                    from funcs.tg_client import ADMIN_ID, tg_call
                    log_notification("info_report", "uac", "خطای منوی UAC", str(e), target="webhook", status="error")
                    if ADMIN_ID:
                        tg_call("sendMessage", {"chat_id": ADMIN_ID, "text": f"⚠️ <b>[UAC Menu Error]</b>\n<code>{str(e)[:200]}</code>\n<i>این خطا خودکار در تاریخچه ثبت شد.</i>", "parse_mode": "HTML"})
                except Exception:
                    pass
                self._send(200, {"ok": False, "error": str(e)})
            return
        self._send(404, {"ok": False})

if __name__ == "__main__":
    get_db().close(); ThreadingHTTPServer(("127.0.77.1", 7010), H).serve_forever()
