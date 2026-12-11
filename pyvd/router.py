#!/usr/bin/env python3
import json, os, sys, threading, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

sys.path.insert(0, "/srv/bzrg/pyvd")
BOT_TOKEN = os.environ.get("UAC_BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("BOT_TOKEN") or ""
ADMIN_ID = str(os.environ.get("ADMIN_TELEGRAM_ID") or os.environ.get("ADMIN_ID") or os.environ.get("CHAT_ID") or "")

def tg_send(method: str, payload: dict):
    if not BOT_TOKEN or not ADMIN_ID:
        return {}
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print("TG_SEND_ERR:", e, flush=True)
        return {"ok": False, "error": str(e)}

class RouterHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _json(self, code: int, obj: dict):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = urlparse(self.path).path.rstrip("/")
        if p in ("", "/health"):
            self._json(200, {"ok": True, "arch": "modular-v2", "pillars": ["uac", "dav", "swp"]})
        elif p == "/swp/state":
            from swp.funcs.tg_card import render_view
            txt, _ = render_view("main")
            self._json(200, {"ok": True, "summary": txt})
        else:
            self._json(404, {"ok": False})

    def do_POST(self):
        p = urlparse(self.path).path.rstrip("/")
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

        # مسیر ۱: درخواست مجوز به UAC (فقط ماژول‌های uac و dav صدا زده می‌شوند)
        # مسیر گلوگاه واقعی: بررسی باز/بسته بودن مسیر و باتری قبل از اجرای هر ابزار
        if p == "/uac/gate":
            from uac.funcs.route_gate import evaluate_traffic
            agent = str(body.get("agent", "muse"))
            target = str(body.get("target", ""))
            res = evaluate_traffic(agent, target)
            if not res.get("allowed"):
                rid = res.get("route_id", target)
                fb = res.get("fallback", "")
                kb_rows = [[{"text": f"🔓 باز کردن مسیر {rid}", "callback_data": f"uac:ropen:{rid}"}]]
                if fb:
                    kb_rows.append([{"text": f"🔀 استفاده از جایگزین ({fb})", "callback_data": f"uac:ropen:{fb}"}])
                alert_txt = (
                    f"\u200f🛡️ <b>[UAC · هشدار گلوگاه]</b>\n"
                    f"🤖 <b>ایجنت متقاضی:</b> <code>{agent}</code>\n"
                    f"🎯 <b>مسیر درخواستی:</b> <code>{target}</code>\n"
                    f"🚫 <b>وضعیت:</b> {res.get('message')}"
                )
                tg_send("sendMessage", {"chat_id": ADMIN_ID, "text": alert_txt, "parse_mode": "HTML", "reply_markup": {"inline_keyboard": kb_rows}})
            self._json(200, res)
            return

        if p == "/uac/request":
            from uac.funcs.tg_card import create_request
            from dav.funcs.advise import get_advice
            rec, text, kb = create_request(body, get_advice)
            tg_send("sendMessage", {"chat_id": ADMIN_ID, "text": text, "parse_mode": "HTML", "reply_markup": kb})
            self._json(200, {"ok": True, "decision": rec})
            return

        # مسیر ۲: اجرای دستی SWP (فقط ماژول swp لود می‌شود)
        if p == "/swp/run":
            from swp.funcs.tg_card import execute_sync
            txt, kb = execute_sync()
            tg_send("sendMessage", {"chat_id": ADMIN_ID, "text": txt, "parse_mode": "HTML", "reply_markup": kb})
            self._json(200, {"ok": True})
            return

        # مسیر ۳: وب‌هوک تلگرام روی 0b.ykno.ir
        if p in ("/tg", "/telegram/webhook", "/webhook", "/uac/webhook") or "update_id" in body:
            self._json(200, {"ok": True})
            cb = body.get("callback_query")
            if cb and str((cb.get("from") or {}).get("id", "")) == ADMIN_ID:
                data = cb.get("data", "")
                msg_id = (cb.get("message") or {}).get("message_id")
                tg_send("answerCallbackQuery", {"callback_query_id": cb.get("id")})
                if data.startswith("uac:"):
                    if data == "uac:rlist":
                        from uac.funcs.route_gate import render_routes_panel
                        txt, kb = render_routes_panel()
                        tg_send("editMessageText", {"chat_id": ADMIN_ID, "message_id": msg_id, "text": txt, "parse_mode": "HTML", "reply_markup": kb})
                    elif data.startswith("uac:rtoggle:"):
                        from uac.funcs.route_gate import toggle_route
                        txt, kb = toggle_route(data.split(":", 2)[2])
                        tg_send("editMessageText", {"chat_id": ADMIN_ID, "message_id": msg_id, "text": txt, "parse_mode": "HTML", "reply_markup": kb})
                    elif data.startswith("uac:ropen:"):
                        import sqlite3
                        rid = data.split(":", 2)[2]
                        conn = sqlite3.connect("/srv/bzrg/teams/atsh/history/uac_compiled.db")
                        conn.execute("UPDATE routes SET enabled=1, allowed_agents='*', risk='GREEN' WHERE route_id=?", (rid,))
                        conn.commit()
                        conn.close()
                        from uac.funcs.route_gate import render_routes_panel
                        txt, kb = render_routes_panel()
                        tg_send("editMessageText", {"chat_id": ADMIN_ID, "message_id": msg_id, "text": f"✅ مسیر <code>{rid}</code> باز و آزاد شد.\n\n" + txt, "parse_mode": "HTML", "reply_markup": kb})
                    else:
                        from uac.funcs.tg_card import handle_callback
                        txt = handle_callback(data)
                        tg_send("editMessageText", {"chat_id": ADMIN_ID, "message_id": msg_id, "text": txt, "parse_mode": "HTML"})
                elif data.startswith("dav:"):
                    from dav.funcs.tg_card import handle_callback
                    txt, kb = handle_callback(data)
                    tg_send("editMessageText", {"chat_id": ADMIN_ID, "message_id": msg_id, "text": txt, "parse_mode": "HTML", "reply_markup": kb})
                elif data.startswith("swp:"):
                    from swp.funcs.tg_card import execute_sync, render_view
                    txt, kb = execute_sync() if data in ("swp:run:all", "swp:run_now") else render_view(data.split(":")[-1])
                    tg_send("editMessageText", {"chat_id": ADMIN_ID, "message_id": msg_id, "text": txt, "parse_mode": "HTML", "reply_markup": kb})
                return

            msg = body.get("message") or {}
            if str((msg.get("from") or {}).get("id", "")) == ADMIN_ID:
                t = (msg.get("text") or "").strip()
                if t.startswith("/routes"):
                    from uac.funcs.route_gate import render_routes_panel
                    txt, kb = render_routes_panel()
                    tg_send("sendMessage", {"chat_id": ADMIN_ID, "text": txt, "parse_mode": "HTML", "reply_markup": kb})
                elif t.startswith("/swp"):
                    from swp.funcs.tg_card import render_view
                    txt, kb = render_view("main")
                    tg_send("sendMessage", {"chat_id": ADMIN_ID, "text": txt, "parse_mode": "HTML", "reply_markup": kb})
                elif t.startswith("/status"):
                    from uac.funcs.battery_op import check_and_reserve
                    b = check_and_reserve("codr0", 0.0)
                    tg_send("sendMessage", {"chat_id": ADMIN_ID, "text": f"🔋 شارژ codr0: {b['remaining']}/{b['max']}", "parse_mode": "HTML"})
            return

        self._json(404, {"ok": False})

if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.77.1", 7010), RouterHandler).serve_forever()
