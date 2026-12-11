#!/usr/bin/env python3
import json, os, sys, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, "/srv/bzrg/pyvd")
from shared.brain import enqueue_to_muse, is_panel_request
from funcs.monitor import control_unit, get_recent_logs, get_statuses
from funcs.nuls_agents import AGENT_META, load_state, save_state, teach_agent
from funcs.ui_nuls import view_agent_page, view_agents_list, view_controls, view_dashboard

TOKEN = os.environ.get("NULS_BOT_TOKEN", "")
SECRET = os.environ.get("NULS_WEBHOOK_SECRET", "")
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
    def do_GET(self): self._ok({"ok": True, "agent": "nuls-spokesperson"})
    def do_POST(self):
        if SECRET and self.headers.get("X-Telegram-Bot-Api-Secret-Token", "") != SECRET:
            self.send_response(403); self.end_headers(); return
        ln = int(self.headers.get("Content-Length") or 0)
        upd = json.loads(self.rfile.read(ln).decode()) if ln else {}
        if "callback_query" in upd:
            cb = upd["callback_query"]; cid = (cb.get("message") or {}).get("chat", {}).get("id"); mid = (cb.get("message") or {}).get("message_id")
            tg("answerCallbackQuery", {"callback_query_id": cb.get("id")})
            if cid == ADMIN:
                p = cb.get("data", "").split(":")
                if p[1] == "menu":
                    t, kb = {"ctrl": view_controls, "agents": view_agents_list}.get(p[2], view_dashboard)()
                elif p[1] == "ag":
                    t, kb = view_agent_page(p[2])
                elif p[1] == "chat":
                    st = load_state(); st["active_chat_agent"] = p[2]; save_state(st)
                    t, kb = f"💬 به <b>{p[2]}</b> وصل شدی. الان مستقیم با خودش حرف بزن (برای برگشت بنویس <code>خروج</code>).", {"inline_keyboard": [[{"text": "🔌 قطع اتصال", "callback_data": "nuls:chat:none"}]]}
                    if p[2] == "none":
                        st["active_chat_agent"] = None; save_state(st)
                        t, kb = view_agents_list()
                elif p[1] == "act":
                    res = control_unit(p[3], p[2]); t, kb = view_controls(); t = res + "\n\n" + t
                elif p[1] == "log":
                    t, kb = get_recent_logs(p[2]), {"inline_keyboard": [[{"text": "⬅️", "callback_data": "nuls:menu:ctrl"}, {"text": "🏠", "callback_data": "nuls:menu:home"}]]}
                else: t, kb = view_dashboard()
                tg("editMessageText", {"chat_id": cid, "message_id": mid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
            self._ok(); return

        msg = upd.get("message") or {}; cid = (msg.get("chat") or {}).get("id"); txt = (msg.get("text") or "").strip()
        if cid == ADMIN and txt:
            st = load_state()
            if is_panel_request(txt):
                t, kb = view_dashboard()
                tg("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
            elif txt == "خروج":
                st["active_chat_agent"] = None; save_state(st)
                tg("sendMessage", {"chat_id": cid, "text": "✅ از گفتگوی مستقیم ایجنت خارج شدی و الان با سخنگوی Nuls حرف می‌زنی."})
            elif txt.startswith("یاد بگیر "):
                head, rule = txt[9:].split(":", 1)
                teach_agent(head.strip().lower(), rule)
                tg("sendMessage", {"chat_id": cid, "text": f"🧠 قانون جدید برای <b>{head.strip()}</b> ثبت شد.", "parse_mode": "HTML"})
            else:
                target_ag = st.get("active_chat_agent")
                rules = st.get("rules", {}).get(target_ag or "gate", [])
                enqueue_to_muse(f"nuls_spokesperson:{target_ag if 'target_ag' in locals() and target_ag else (target if 'target' in locals() and target else 'main')}", cid, txt)
                tg("sendChatAction", {"chat_id": cid, "action": "typing"})
        self._ok()

if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.77.1", 7021), Handler).serve_forever()