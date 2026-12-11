#!/usr/bin/env python3
import json, os, sys, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, "/srv/bzrg/pyvd")
from shared.brain import enqueue_to_muse, is_panel_request, run_conscious_agent
from funcs.actions import get_ment_status, run_scout
from funcs.memory import add_preference, load_mem, save_mem, set_scout_mode
from funcs.ui_muss import view_agent_page, view_agents_list, view_home, view_memory, view_scout_modes

TOKEN = os.environ.get("MUSS_BOT_TOKEN", "")
SECRET = os.environ.get("MUSS_WEBHOOK_SECRET", "")
ADMIN = int(os.environ.get("ADMIN_TELEGRAM_ID", "0") or 0)

def tg(method, payload):
    if not TOKEN: return
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}", data=json.dumps(payload, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try: urllib.request.urlopen(req, timeout=12).read()
    except Exception: pass

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _ok(self, obj=None):
        b = json.dumps(obj or {"ok": True}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self): self._ok({"ok": True, "agent": "muss-spokesperson"})
    def do_POST(self):
        if SECRET and self.headers.get("X-Telegram-Bot-Api-Secret-Token", "") != SECRET:
            self.send_response(403); self.end_headers(); return
        ln = int(self.headers.get("Content-Length") or 0)
        upd = json.loads(self.rfile.read(ln).decode()) if ln else {}
        if "callback_query" in upd:
            cb = upd["callback_query"]; cid = (cb.get("message") or {}).get("chat", {}).get("id"); mid = (cb.get("message") or {}).get("message_id")
            tg("answerCallbackQuery", {"callback_query_id": cb.get("id")})
            if cid == ADMIN:
                p = (cb.get("data", "") + "::::::").split(":")
                if p[1] == "menu":
                    t, kb = {"scout": view_scout_modes, "mem": view_memory, "agents": view_agents_list}.get(p[2], view_home)()
                    if p[2] == "ment": t, kb = get_ment_status(), {"inline_keyboard": [[{"text": "🏠", "callback_data": "muss:menu:home"}]]}
                elif p[1] == "ag":
                    t, kb = view_agent_page(p[2])
                elif p[1] == "chat":
                    m = load_mem(); m["active_chat_agent"] = None if p[2] == "none" else p[2]; save_mem(m)
                    t, kb = (view_agents_list() if p[2] == "none" else (f"💬 به <b>{p[2]}</b> وصل شدی. پیام بده (برای خروج بنویس <code>خروج</code>).", {"inline_keyboard": [[{"text": "🔌 قطع اتصال", "callback_data": "muss:chat:none"}]]}))
                elif p[1] == "mode":
                    set_scout_mode(p[2]); t, kb = view_scout_modes()
                else: t, kb = view_home()
                tg("editMessageText", {"chat_id": cid, "message_id": mid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
            self._ok(); return

        msg = upd.get("message") or {}; cid = (msg.get("chat") or {}).get("id"); txt = (msg.get("text") or "").strip()
        if cid == ADMIN and txt:
            m = load_mem()
            if is_panel_request(txt):
                t, kb = view_home()
                tg("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
            elif txt == "خروج":
                m["active_chat_agent"] = None; save_mem(m)
                tg("sendMessage", {"chat_id": cid, "text": "✅ از گفتگوی مستقیم ایجنت خارج شدی و الان با سخنگوی Muss حرف می‌زنی."})
            elif txt.startswith("یاد بگیر:") or txt.startswith("یادبگیر:"):
                add_preference(txt.split(":", 1)[1])
                tg("sendMessage", {"chat_id": cid, "text": "🧠 به حافظه بلندمدت Muss اضافه شد."})
            elif txt.startswith("جستجو:") or m.get("active_chat_agent") == "scout":
                q = txt.split(":", 1)[1].strip() if txt.startswith("جستجو:") else txt
                tg("sendMessage", {"chat_id": cid, "text": run_scout(q), "parse_mode": "HTML"})
            else:
                target = m.get("active_chat_agent") or "MausBot-Conscious"
                tg("sendChatAction", {"chat_id": cid, "action": "typing"})
                rep = msg.get("reply_to_message") or {}
                rep_txt = (rep.get("text") or rep.get("caption") or "").strip()
                ans = run_conscious_agent(f"Muss-{target}", cid, txt, reply_context=rep_txt)
                tg("sendMessage", {"chat_id": cid, "text": ans})
        self._ok()

if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.77.1", 7103), Handler).serve_forever()