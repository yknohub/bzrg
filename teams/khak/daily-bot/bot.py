#!/usr/bin/env python3
import hmac, html, json, os, sys, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/pyvd")
from shared.llm_client import chat_completion, get_vault_secret, notify_uac

ROLE = os.environ.get("BOT_ROLE", "public").strip().lower()
HOST = "127.0.77.1"
PORT = int(os.environ.get("BOT_PORT", "7042" if ROLE == "public" else "7041"))
REG_URL = "http://127.0.77.1:7040"
UAC_URL = "http://127.0.77.1:7010"
ADMIN_ID = int(os.environ.get("ADMIN_ID", "274004907"))
LOG_PATH = Path(f"/srv/bzrg/teams/khak/logs/{ROLE}_bot.jsonl")
EXECUTOR = ThreadPoolExecutor(max_workers=8)

def log_event(level: str, event: str, **fields):
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.now(timezone.utc).isoformat(), "level": level, "role": ROLE, "event": event, **fields}
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass

def _bot_token() -> str:
    return get_vault_secret("pub_admin_bot_token" if ROLE == "admin" else "pub_public_bot_token")

def _webhook_secret() -> str:
    return get_vault_secret("pub_admin_webhook_secret" if ROLE == "admin" else "pub_public_webhook_secret")

def _reg_token() -> str:
    return get_vault_secret("pub_registry_token")

def tg_api(method: str, payload: dict) -> dict:
    tok = _bot_token()
    if not tok:
        log_event("ERROR", "missing_bot_token")
        return {"ok": False}
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{tok}/{method}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        return json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
    except Exception as e:
        log_event("ERROR", "tg_api_failed", method=method, error=str(e))
        return {"ok": False, "error": str(e)}

def tg_send(chat_id: int, text: str, parse_mode: str = "HTML", reply_markup: dict = None) -> bool:
    tok = _bot_token()
    if not tok:
        log_event("ERROR", "missing_bot_token")
        return False
    chunks = [text[i:i+3900] for i in range(0, len(text), 3900)] or ["(خالی)"]
    for idx, chunk in enumerate(chunks):
        payload = {"chat_id": chat_id, "text": chunk}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup and idx == len(chunks) - 1:
            payload["reply_markup"] = reply_markup
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            res = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
            if not res.get("ok"):
                return False
        except Exception as e:
            if parse_mode:
                return tg_send(chat_id, text, parse_mode="", reply_markup=reply_markup)
            log_event("ERROR", "tg_send_failed", chat_id=chat_id, error=str(e))
            return False
    return True

def reg_call(path: str, data: dict = None) -> tuple[int, dict]:
    hdrs = {"X-Internal-Token": _reg_token()}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{REG_URL}{path}", data=json.dumps(data).encode("utf-8"), headers=hdrs, method="POST")
    else:
        req = urllib.request.Request(f"{REG_URL}{path}", headers=hdrs, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=4) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {"ok": False}
    except Exception as e:
        notify_uac(f"{ROLE}-bot", "خطای اتصال به رجیستری کاربران", str(e))
        return 503, {"ok": False, "error": str(e)}

def notify_uac_permission(uid: int, username: str, first_name: str):
    uname = f"@{username}" if username else (first_name or str(uid))
    payload = {
        "agent": "public-bot",
        "kind": "approval",
        "target": f"tg_user:{uid}",
        "title": f"درخواست مجوز کاربر جدید ({uname})",
        "detail": f"شناسه تلگرام: {uid}\nنام کاربری: {uname}\nوضعیت: در انتظار تایید مدیر",
        "send_telegram": True,
        "reply_markup": {
            "inline_keyboard": [[
                {"text": "✅ تایید", "callback_data": f"uac:pub:app:{uid}"},
                {"text": "❌ رد", "callback_data": f"uac:pub:rej:{uid}"},
                {"text": "🚫 مسدود", "callback_data": f"uac:pub:blk:{uid}"},
            ]]
        },
    }
    try:
        req = urllib.request.Request(
            f"{UAC_URL}/uac/notify",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=3).read()
    except Exception as e:
        log_event("WARN", "uac_notify_failed", uid=uid, error=str(e))

def content_to_nodes(content: str) -> list:
    nodes = []
    for block in content.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        if block.startswith("# "):
            nodes.append({"tag": "h3", "children": [block[2:].strip()]})
        elif block.startswith("## "):
            nodes.append({"tag": "h4", "children": [block[3:].strip()]})
        elif block.startswith("- ") or block.startswith("* "):
            items = [line.strip()[2:].strip() for line in block.splitlines() if line.strip().startswith(("- ", "* "))]
            nodes.append({"tag": "ul", "children": [{"tag": "li", "children": [it]} for it in items]})
        else:
            nodes.append({"tag": "p", "children": [block]})
    return nodes or [{"tag": "p", "children": [content]}]

def publish_telegraph(title: str, content: str) -> str:
    t_tok = get_vault_secret("pub_telegraph_token")
    if not t_tok:
        return "❌ توکن Telegraph در خزانه UAC ثبت نشده است."
    nodes = content_to_nodes(content)
    payload = json.dumps({"access_token": t_tok, "title": title[:120], "content": nodes, "return_content": False}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request("https://api.telegra.ph/createPage", data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        res = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
        if res.get("ok"):
            return f"✅ منتشر شد:\n{res['result']['url']}"
        return f"❌ خطای Telegraph: {res.get('error', 'unknown')}"
    except Exception as e:
        return f"❌ خطای اتصال به Telegraph: {e}"

def _handle_admin_callback(cb: dict):
    cid = ((cb.get("message") or {}).get("chat") or {}).get("id")
    mid = (cb.get("message") or {}).get("message_id")
    uid = (cb.get("from") or {}).get("id")
    data = cb.get("data") or ""
    if uid != ADMIN_ID:
        tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": "⛔️ فقط مدیر مجاز است.", "show_alert": True})
        return
    parts = data.split(":")
    if len(parts) == 3 and parts[0] == "adm" and parts[1] in ("app", "rej", "blk") and parts[2].lstrip("-").isdigit():
        ep = {"app": "/approve", "rej": "/reject", "blk": "/block"}[parts[1]]
        target_uid = int(parts[2])
        code, res = reg_call(ep, {"tg_id": target_uid})
        label = {"app": "✅ تایید شد", "rej": "❌ رد شد", "blk": "🚫 مسدود شد"}[parts[1]]
        tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": f"{label} ({code})"})
        if cid and mid:
            tg_api("editMessageText", {
                "chat_id": cid,
                "message_id": mid,
                "text": f"🛡️ <b>[مجوز کاربر]</b>\n• <b>شناسه:</b> <code>{target_uid}</code>\n• <b>وضعیت:</b> {label}",
                "parse_mode": "HTML",
            })


def _swp_modules():
    p = "/srv/bzrg/teams/atsh/swp/funcs"
    if p not in sys.path:
        sys.path.insert(0, p)
    import tg_storage, swp_ledger
    return tg_storage, swp_ledger

def _is_user_authorized(uid: int) -> bool:
    if uid == ADMIN_ID:
        return True
    if ROLE == "admin":
        return False
    code, chk = reg_call(f"/check?tg_id={uid}")
    return code == 200 and bool(chk.get("allowed"))

def _handle_inline_query(iq: dict):
    uid = (iq.get("from") or {}).get("id") or 0
    if not _is_user_authorized(uid):
        tg_api("answerInlineQuery", {"inline_query_id": iq.get("id"), "results": [], "cache_time": 5, "is_personal": True})
        return
    q_raw = (iq.get("query") or "").strip()
    if q_raw.startswith("swp:"):
        q_raw = q_raw[4:].strip()
    tg_storage, swp_ledger = _swp_modules()
    cards = swp_ledger.query_cards(query=q_raw, limit=8)
    if q_raw and ":" not in q_raw:
        seen = {c["file_id"] for c in cards}
        for c in swp_ledger.query_cards(topic_class=q_raw.lower(), limit=8):
            if c["file_id"] not in seen:
                cards.append(c)
                seen.add(c["file_id"])
    cards = [c for c in cards if (c.get("dest_msg_id") or "").strip().isdigit()][:5]
    results = []
    for c in cards:
        fname = Path(c["path"]).name
        top = c.get("topic_class") or "sayer"
        durl = c.get("dest_url") or ""
        results.append({
            "type": "article",
            "id": c["file_id"],
            "title": f"📄 {fname}",
            "description": f"{c['category']} | {top} | msg:{c['dest_msg_id']}",
            "input_message_content": {
                "message_text": f"📦 <b>{html.escape(fname)}</b>\n• شناسه: <code>{c['file_id']}</code> | موضوع: <code>{top}</code>" + (f"\n• آرشیو: {durl}" if durl else ""),
                "parse_mode": "HTML",
            },
            "reply_markup": {
                "inline_keyboard": [[{"text": "📥 کپی مستقیم در این چت", "callback_data": f"swp_cp:{c['file_id']}"}]]
            },
        })
    tg_api("answerInlineQuery", {"inline_query_id": iq.get("id"), "results": results, "cache_time": 5, "is_personal": True})

def _handle_swp_copy_callback(cb: dict) -> bool:
    data = cb.get("data") or ""
    if not data.startswith("swp_cp:"):
        return False
    uid = (cb.get("from") or {}).get("id") or 0
    if not _is_user_authorized(uid):
        tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": "⛔️ دسترسی غیرمجاز", "show_alert": True})
        return True
    fid = data.split(":", 1)[1].strip()
    cid = ((cb.get("message") or {}).get("chat") or {}).get("id")
    if not cid:
        tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": "⚠️ برای کپی مستقیم، بات باید در چت حضور داشته باشد.", "show_alert": True})
        return True
    tg_storage, _ = _swp_modules()
    res = tg_storage.copy_card_to_chat(cid, fid, bot_token=_bot_token())
    if res.get("ok"):
        tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": "✅ فایل از انبار کپی شد"})
    else:
        tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": f"❌ خطا: {res.get('error', 'unknown')}"[:180], "show_alert": True})
    return True

def process_update(upd: dict):
    if "inline_query" in upd:
        _handle_inline_query(upd["inline_query"])
        return
    if "callback_query" in upd:
        if _handle_swp_copy_callback(upd["callback_query"]):
            return
        if ROLE == "admin":
            _handle_admin_callback(upd["callback_query"])
        return

    msg = upd.get("message") or {}
    chat = msg.get("chat") or {}
    cid = chat.get("id")
    chat_type = (chat.get("type") or "private").lower()
    uid = (msg.get("from") or {}).get("id")
    unm = (msg.get("from") or {}).get("username", "")
    fnm = (msg.get("from") or {}).get("first_name", "")
    txt = (msg.get("text") or "").strip()
    if not cid or not uid or not txt:
        return

    # /fetch <query> handler (works in DM and group for authorized users)
    cmd_head = txt.split()[0].split("@")[0].lower() if txt.startswith("/") else ""
    if cmd_head == "/fetch":
        if not _is_user_authorized(uid):
            if chat_type == "private":
                tg_send(cid, "⛔️ شما مجوز استفاده از /fetch را ندارید.")
            return
        q_fetch = txt.split(None, 1)[1].strip() if len(txt.split(None, 1)) > 1 else ""
        if not q_fetch:
            tg_send(cid, "⚠️ فرمت: <code>/fetch &lt;عبارت یا topic:elmi&gt;</code>")
            return
        tg_storage, _ = _swp_modules()
        fres = tg_storage.fetch_and_forward(cid, q_fetch, limit=5, bot_token=_bot_token())
        if fres.get("count", 0) == 0:
            err_note = f" ({html.escape(str(fres.get('errors')[0].get('error')))})" if fres.get("errors") else ""
            tg_send(cid, f"🔍 فایلی با «{html.escape(q_fetch)}» در انبار یافت نشد.{err_note}")
        return

    if chat_type in ("group", "supergroup") and not _is_user_authorized(uid):
        return

    try:
        if ROLE == "admin":
            if uid != ADMIN_ID:
                tg_send(cid, "⛔️ این گفتگو فقط برای مدیر مجاز است.")
                return
            if txt == "/pending":
                code, res = reg_call("/pending")
                items = res.get("pending", []) if code == 200 else []
                if not items:
                    tg_send(cid, "✅ هیچ کاربری در صف انتظار نیست.")
                else:
                    lines = ["⏳ <b>کاربران در انتظار مجوز:</b>"]
                    kb_rows = []
                    for u in items[:10]:
                        u_id = u["tg_id"]
                        u_lbl = f"@{html.escape(u.get('username') or '-')}" if u.get("username") else html.escape(u.get("first_name") or str(u_id))
                        lines.append(f"• <code>{u_id}</code> ({u_lbl})")
                        kb_rows.append([
                            {"text": f"✅ تایید {u_id}", "callback_data": f"adm:app:{u_id}"},
                            {"text": f"❌ رد {u_id}", "callback_data": f"adm:rej:{u_id}"},
                        ])
                    tg_send(cid, "\n".join(lines), reply_markup={"inline_keyboard": kb_rows})
                return
            if txt.startswith("/set_quota "):
                parts = txt.split()
                if len(parts) != 3 or not parts[1].lstrip("-").isdigit() or not parts[2].isdigit():
                    tg_send(cid, "⚠️ فرمت صحیح: <code>/set_quota 123456 50</code>")
                    return
                code, res = reg_call("/set-quota", {"tg_id": int(parts[1]), "quota_daily": int(parts[2])})
                tg_send(cid, f"✅ سهمیه روزانه تنظیم شد ({code}): <code>{html.escape(json.dumps(res))}</code>")
                return
            if txt.startswith("/set_role "):
                parts = txt.split()
                if len(parts) != 3 or not parts[1].lstrip("-").isdigit() or parts[2].lower() not in ("public", "vip", "admin"):
                    tg_send(cid, "⚠️ فرمت صحیح: <code>/set_role 123456 vip</code>")
                    return
                code, res = reg_call("/set-role", {"tg_id": int(parts[1]), "role": parts[2].lower()})
                tg_send(cid, f"✅ نقش کاربر تنظیم شد ({code}): <code>{html.escape(json.dumps(res))}</code>")
                return
            if txt.startswith("/approve ") or txt.startswith("/reject ") or txt.startswith("/block "):
                cmd, raw_id = txt.split(" ", 1)
                if not raw_id.strip().lstrip("-").isdigit():
                    tg_send(cid, "⚠️ فرمت صحیح: <code>/approve 123456</code>")
                    return
                ep = {"/approve": "/approve", "/reject": "/reject", "/block": "/block"}[cmd]
                code, res = reg_call(ep, {"tg_id": int(raw_id.strip())})
                tg_send(cid, f"✅ انجام شد ({code}): <code>{html.escape(json.dumps(res))}</code>")
                return
            if txt.startswith("/publish "):
                body = txt[9:].strip()
                title, content = (body.split("|", 1) + [""])[:2] if "|" in body else ("گزارش تحقیقاتی CCIL", body)
                tg_send(cid, publish_telegraph(title.strip(), content.strip() or title.strip()))
                return

            llm = chat_completion("admin-bot", [{"role": "user", "content": txt}], models=["oc/deepseek-v4.1-flash-free", "gemini-2.5-flash", "fast"])
            if llm.get("ok"):
                tg_send(cid, f"🧠 <b>پاسخ تحقیقاتی:</b>\n{html.escape(llm['reply'])}")
            else:
                tg_send(cid, f"⚠️ {html.escape(llm.get('error', 'خطای نامشخص'))}")
            return

        if txt == "/start":
            code_chk, chk = reg_call(f"/check?tg_id={uid}")
            if code_chk == 200 and chk.get("allowed"):
                tg_send(cid, "👋 شما قبلاً ثبت‌نام و تایید شده‌اید. سوال خود را بپرسید.")
                return
            code, res = reg_call("/register", {"tg_id": uid, "username": unm, "first_name": fnm})
            if code != 200:
                tg_send(cid, "⚠️ خطا در ارتباط با سرور ثبت‌نام؛ لحظاتی بعد تلاش کنید.")
                return
            st = res.get("status")
            if st == "active":
                tg_send(cid, "👋 خوش آمدید! دسترسی شما فعال است. سوال خود را بپرسید.")
            elif st == "blocked":
                tg_send(cid, "🚫 دسترسی شما مسدود شده است.")
            else:
                if not res.get("existing"):
                    notify_uac_permission(uid, unm, fnm)
                tg_send(cid, "درخواست شما ثبت شد. منتظر تایید مدیر بمانید.")
            return

        code, chk = reg_call(f"/check?tg_id={uid}")
        if code == 404:
            tg_send(cid, "ابتدا دستور /start را بزنید تا درخواست شما ثبت شود.")
            return
        if code != 200:
            tg_send(cid, "⚠️ سرویس احراز هویت موقتاً در دسترس نیست.")
            return
        if not chk.get("allowed"):
            st = chk.get("status")
            if st == "active" and chk.get("quota_remaining", 0) <= 0:
                tg_send(cid, "سهمیه روزانه شما به پایان رسید")
            elif st == "blocked":
                tg_send(cid, "🚫 حساب شما مسدود است.")
            else:
                tg_send(cid, "⏳ حساب شما هنوز تایید نشده است. منتظر تایید مدیر بمانید.")
            return

        user_role = str(chk.get("role") or "public").lower()
        models = ["oc/deepseek-v4.1-flash-free", "gemini-2.5-flash", "fast"]
        llm = chat_completion("public-bot", [{"role": "user", "content": txt}], models=models)
        if not llm.get("ok"):
            tg_send(cid, f"⚠️ {html.escape(llm.get('error', 'پاسخ‌گویی موقتاً ناموفق بود.'))}")
            return

        if tg_send(cid, html.escape(llm["reply"])):
            reg_call("/consume", {"tg_id": uid, "amount": 1})
    except Exception as e:
        log_event("ERROR", "process_update_crash", uid=uid, error=str(e))
        notify_uac(f"{ROLE}-bot", "خطای کارگزار", str(e))

class WebhookHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes = b"{}"):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") == "/health":
            self._send(200, json.dumps({"ok": True, "role": ROLE, "port": PORT}).encode())
            return
        self._send(404)

    def do_POST(self):
        expected_sec = _webhook_secret()
        got_sec = (self.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
        if expected_sec and not hmac.compare_digest(got_sec, expected_sec):
            log_event("WARN", "invalid_webhook_secret")
            self._send(403, b'{"ok":false}')
            return
        try:
            ln = int(self.headers.get("Content-Length") or 0)
            upd = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
        except Exception:
            self._send(400, b'{"ok":false,"error":"invalid_json"}')
            return

        self._send(200, b'{"ok":true}')
        EXECUTOR.submit(process_update, upd)

if __name__ == "__main__":
    log_event("INFO", "bot_started", port=PORT)
    ThreadingHTTPServer((HOST, PORT), WebhookHandler).serve_forever()
