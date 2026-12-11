#!/usr/bin/env python3
import hmac, html, json, os, shutil, sqlite3, subprocess, sys, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/pyvd")
from shared.llm_client import chat_completion, get_vault_secret, notify_uac

ROLE = os.environ.get("BOT_ROLE", "public").strip().lower()
HOST = "127.0.77.1"
PORT = int(os.environ.get("BOT_PORT", "7042"))
REG_URL = "http://127.0.77.1:7040"
UAC_URL = "http://127.0.77.1:7010"
ADMIN_ID = int(os.environ.get("ADMIN_ID", "274004907"))
UAC_BOT_URL = os.environ.get("UAC_BOT_URL", "https://t.me/Uac0bot")
REGISTRY_JSON = Path("/srv/bzrg/pyvd/bots_core/registry.json")
LOG_PATH = Path("/srv/bzrg/teams/khak/logs/daily_bot.jsonl")
EXECUTOR = ThreadPoolExecutor(max_workers=8)

def log_event(level: str, event: str, **fields):
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.now(timezone.utc).isoformat(), "level": level, "role": "daily", "event": event, **fields}
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass

def _daily_cfg() -> dict:
    try:
        if REGISTRY_JSON.exists():
            return json.loads(REGISTRY_JSON.read_text(encoding="utf-8")).get("daily-bot", {})
    except Exception:
        pass
    return {}

def _bot_token() -> str:
    k = _daily_cfg().get("bot_token_key") or "pub_admin_bot_token"
    return get_vault_secret(k)

def _webhook_secret() -> str:
    k = _daily_cfg().get("webhook_secret_key") or "pub_public_webhook_secret"
    return get_vault_secret(k)

def _storage_bot_token() -> str:
    k = _daily_cfg().get("storage_bot_token_key") or "pub_storage_bot_token"
    return get_vault_secret(k)

def _storage_webhook_secret() -> str:
    k = _daily_cfg().get("storage_webhook_secret_key") or "pub_storage_webhook_secret"
    return get_vault_secret(k)

def _reg_token() -> str:
    return get_vault_secret("pub_registry_token")

def tg_api(method: str, payload: dict, token: str = "") -> dict:
    tok = token or _bot_token()
    if not tok:
        log_event("ERROR", "missing_bot_token", method=method)
        return {"ok": False, "error": "missing_bot_token"}
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{tok}/{method}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        return json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        if method == 'answerCallbackQuery' and e.code == 400:
            log_event('WARN', 'tg_cbq_expired', method=method, code=e.code)
        else:
            log_event("ERROR", "tg_api_failed", method=method, code=e.code, error=body[:300])
        return {"ok": False, "error": body[:300]}
    except Exception as e:
        log_event("ERROR", "tg_api_failed", method=method, error=str(e))
        return {"ok": False, "error": str(e)}

def tg_send(chat_id: int, text: str, parse_mode: str = "HTML", reply_markup: dict = None, token: str = "", thread_id: int = 0) -> dict:
    try:
        cid_int = int(chat_id)
    except Exception:
        cid_int = 0
    if not ((cid_int > 10000) or (cid_int < -10000)):
        log_event("WARN", "tg_send_skipped_invalid_chat_id", chat_id=chat_id)
        return {"ok": False, "skipped": True, "error": "invalid_or_test_chat_id"}
    tok = token or _bot_token()
    if not tok:
        log_event("ERROR", "missing_bot_token", chat_id=chat_id)
        return {"ok": False, "error": "missing_bot_token"}
    chunks = [text[i:i+3900] for i in range(0, len(text), 3900)] or ["(خالی)"]
    last_mid = None
    for idx, chunk in enumerate(chunks):
        payload = {"chat_id": chat_id, "text": chunk}
        if thread_id:
            payload["message_thread_id"] = int(thread_id)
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
                return {"ok": False, "error": str(res)}
            last_mid = (res.get("result") or {}).get("message_id")
            log_event("INFO", "tg_send_ok", chat_id=chat_id, message_id=last_mid)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            if parse_mode:
                return tg_send(chat_id, text, parse_mode="", reply_markup=reply_markup, token=tok, thread_id=thread_id)
            log_event("ERROR", "tg_send_failed", chat_id=chat_id, code=e.code, error=err_body[:300])
            return {"ok": False, "code": e.code, "error": err_body[:300]}
        except Exception as e:
            if parse_mode:
                return tg_send(chat_id, text, parse_mode="", reply_markup=reply_markup, token=tok, thread_id=thread_id)
            log_event("ERROR", "tg_send_failed", chat_id=chat_id, error=str(e))
            return {"ok": False, "error": str(e)}
    return {"ok": True, "message_id": last_mid}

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
        notify_uac("daily-bot", "خطای اتصال به رجیستری کاربران", str(e))
        return 503, {"ok": False, "error": str(e)}

def notify_uac_permission(uid: int, username: str, first_name: str):
    uname = f"@{username}" if username else (first_name or str(uid))
    payload = {
        "agent": "daily-bot",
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

def _swp_modules():
    p = "/srv/bzrg/teams/atsh/swp/funcs"
    if p not in sys.path:
        sys.path.insert(0, p)
    import tg_storage, swp_ledger
    return tg_storage, swp_ledger

DAILY_SYS_PROMPT = (
    "تو بات روزمرگی هستی؛ هویت ترمینالی/opencode نداری؛ "
    "فهرست فرمان slash نمی‌دهی؛ اگر فرمان ناشناخته دیدی فقط راهنمای کوتاه /tabs /new /close /branch /merge /history /bug /dg را بگو."
)
APPROVED_COMMANDS = {"/start", "/admin", "/pending", "/new", "/tabs", "/close", "/branch", "/merge", "/history", "/fetch", "/bug", "/dg"}

def _cs_mgr():
    p = "/srv/bzrg/teams/atsh/uac"
    if p not in sys.path:
        sys.path.insert(0, p)
    from funcs import chat_session_mgr
    return chat_session_mgr

def _issue_mgr():
    p = "/srv/bzrg/teams/atsh/uac"
    if p not in sys.path:
        sys.path.insert(0, p)
    from funcs import issue_mgr
    return issue_mgr

def _cold_confirm_kb(code: str) -> dict:
    return {"inline_keyboard": [[
        {"text": "✅ همین بود نگه دار", "callback_data": f"tab:keep:{code}"},
        {"text": "❌ برگرد به سرد", "callback_data": f"tab:arch:{code}"},
    ]]}

def _is_user_authorized(uid: int) -> bool:
    if uid == ADMIN_ID:
        return True
    code, chk = reg_call(f"/check?tg_id={uid}")
    return code == 200 and bool(chk.get("allowed"))

def _render_sepban_card() -> str:
    du = shutil.disk_usage("/")
    free_gb = round(du.free / (1024**3), 2)
    disk_pct = round((du.used / du.total) * 100, 1)
    ch_id = get_vault_secret("pub_storage_channel_id") or "-"
    orphans = 0
    last_url = "—"
    try:
        _, swp_ledger = _swp_modules()
        conn = swp_ledger.get_swp_db()
        orphans = conn.execute("SELECT COUNT(*) FROM file_cards WHERE destination='pending' OR status='orphan'").fetchone()[0]
        row = conn.execute("SELECT dest_url FROM file_cards WHERE dest_url!='' ORDER BY created_at DESC LIMIT 1").fetchone()
        if row and row[0]:
            last_url = row[0]
        conn.close()
    except Exception:
        pass
    return (
        "🛡️ <b>سپ‌بان (نگهبان انبار رسانه)</b>\n"
        f"• 💾 <b>دیسک آزاد:</b> {free_gb} GB ({100 - disk_pct:.1f}% آزاد)\n"
        f"• 🕵️ <b>یتیم‌های در انتظار:</b> {orphans}\n"
        f"• 🔗 <b>آخرین آپلود انبار:</b> {last_url}\n"
        f"• 📢 <b>آیدی کانال انبار:</b> <code>{html.escape(ch_id)}</code>"
    )

def handle_storage_update(upd: dict):
    msg = upd.get("message") or {}
    cid = (msg.get("chat") or {}).get("id")
    txt = (msg.get("text") or "").strip()
    if not cid or not txt:
        return
    tok = _storage_bot_token()
    cmd_head = txt.split()[0].split("@")[0].lower() if txt.startswith("/") else ""
    if cmd_head in ("/start", "/status"):
        tg_send(cid, _render_sepban_card(), token=tok)
    else:
        tg_send(cid, "ℹ️ من <b>سپ‌بان</b> هستم؛ فقط دستورات <code>/start</code> و <code>/status</code> را پاسخ می‌دهم.", token=tok)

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

def _forum_close_stale(cid: int, stale_list: list):
    for st in stale_list:
        tid = int(st.get("thread_id") or 0)
        if tid > 0:
            tg_api("closeForumTopic", {"chat_id": cid, "message_thread_id": tid})
            tname = str(st.get("title") or st.get("code") or "")
            if not tname.startswith("⚪"):
                tg_api("editForumTopic", {"chat_id": cid, "message_thread_id": tid, "name": f"⚪ {tname}"[:120]})

def _topic_jump_url(cid: int, tid: int) -> str:
    sc = str(cid)
    internal = sc[4:] if sc.startswith("-100") else str(abs(cid))
    return f"https://t.me/c/{internal}/{tid}"

def _handle_tab_callback(cb: dict):
    uid = (cb.get("from") or {}).get("id") or 0
    if not _is_user_authorized(uid):
        tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": "⛔️ دسترسی غیرمجاز", "show_alert": True})
        return
    cid = ((cb.get("message") or {}).get("chat") or {}).get("id")
    data = cb.get("data") or ""
    parts = data.split(":", 2)
    act = parts[1] if len(parts) > 1 else ""
    code = parts[2] if len(parts) > 2 else ""
    cs = _cs_mgr()
    if act in ("sel", "reopen") and cid and code:
        res = cs.switch_or_reopen_tab("daily-bot", cid, code, reopen=(act == "reopen"))
        if res.get("ok"):
            tid = int(res.get("thread_id") or 0)
            if act == "reopen" and tid > 0:
                tg_api("reopenForumTopic", {"chat_id": cid, "message_thread_id": tid})
                clean_nm = str(res.get("title") or code).lstrip("⚪ ").strip()
                tg_api("editForumTopic", {"chat_id": cid, "message_thread_id": tid, "name": clean_nm[:120]})
            tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": f"روی تب {code} هستی"})
            tg_send(cid, f"📌 روی تب <code>{code}</code> هستی ({html.escape(res.get('title', ''))}).", thread_id=tid)
        else:
            tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": "یافت نشد"})
    elif act in ("keep", "arch") and cid and code:
        keep = (act == "keep")
        cs.confirm_cold_restore("daily-bot", cid, code, keep=keep)
        lbl = "✅ نشست در حالت فعال نگه داشته شد." if keep else "❄️ نشست به آرشیو سرد برگردانده شد."
        tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": lbl[:180]})
        tg_send(cid, lbl)

def _handle_admin_callback(cb: dict):
    cid = ((cb.get("message") or {}).get("chat") or {}).get("id")
    mid = (cb.get("message") or {}).get("message_id")
    uid = (cb.get("from") or {}).get("id")
    data = cb.get("data") or ""
    if uid != ADMIN_ID:
        tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": "⛔️ فقط مدیر مجاز است.", "show_alert": True})
        return
    if data == "daily:stats":
        du = shutil.disk_usage("/")
        pct = round((du.used / du.total) * 100, 1)
        svcs = []
        for s in ["bzrg-dailybot", "bzrg-uac", "9router", "bzrg-user-registry"]:
            r = subprocess.run(["systemctl", "is-active", s], capture_output=True, text=True)
            svcs.append(f"• <code>{s}</code>: <b>{r.stdout.strip()}</b>")
        tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id")})
        if cid:
            tg_send(cid, f"📊 <b>آمار سیستم</b>\n• دیسک: <b>{pct}%</b>\n" + "\n".join(svcs))
        return
    if data == "daily:vault":
        keys = ["pub_admin_bot_token", "pub_public_bot_token", "pub_github_token", "pub_cloudflare_token", "pub_storage_bot_token", "pub_storage_channel_id"]
        lines = ["🔑 <b>وضعیت کلیدهای خزانه:</b>"]
        for k in keys:
            v = get_vault_secret(k)
            lines.append(f"• <code>{k}</code>: {'✅ ثبت‌شده' if v else '❌ خالی'}")
        lines.append("\nبرای ویرایش از پنل UAC استفاده کنید.")
        tg_api("answerCallbackQuery", {"callback_query_id": cb.get("id")})
        if cid:
            tg_send(cid, "\n".join(lines))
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

def process_update(upd: dict, route: str = "daily"):
    if route == "storage":
        handle_storage_update(upd)
        return
    if "inline_query" in upd:
        _handle_inline_query(upd["inline_query"])
        return
    if "callback_query" in upd:
        cb = upd["callback_query"]
        cdata = cb.get("data") or ""
        if cdata.startswith("tab:"):
            _handle_tab_callback(cb)
            return
        if _handle_swp_copy_callback(cb):
            return
        _handle_admin_callback(cb)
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

    try:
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

        if cmd_head in ("/tabs", "/history", "/new", "/close", "/branch", "/merge", "/bug", "/dg") or (cmd_head.startswith("/") and cmd_head not in APPROVED_COMMANDS):
            if cmd_head not in ("/start",) and not _is_user_authorized(uid):
                if chat_type == "private":
                    tg_send(cid, "⛔️ دسترسی غیرمجاز.")
                return
            is_grp = chat_type in ("group", "supergroup")
            cur_tid = int(msg.get("message_thread_id") or 0)
            if cmd_head == "/tabs":
                td = _cs_mgr().list_tab_sessions("daily-bot", cid)
                _forum_close_stale(cid, td.get("closed_stale", []))
                tabs = td.get("tabs", [])
                if not tabs:
                    tg_send(cid, "📭 تب بازی در ۴۸ ساعت اخیر نیست. با /new تاپیک جدید بسازید.", thread_id=cur_tid)
                else:
                    btns = []
                    for t in tabs:
                        tid = int(t.get("thread_id") or 0)
                        is_cur = (tid > 0 and tid == cur_tid) or (tid == 0 and t["code"] == td.get("active_code"))
                        lbl = ("🟢 " if is_cur else "") + f"{t['code']} · {t['title'][:16]}"
                        if tid > 0:
                            btns.append([{"text": lbl, "url": _topic_jump_url(cid, tid)}])
                        else:
                            btns.append([{"text": lbl, "callback_data": f"tab:sel:{t['code']}"}])
                    tg_send(cid, "🗂 <b>تب‌های باز (کمتر از ۴۸ ساعت):</b>", reply_markup={"inline_keyboard": btns}, thread_id=cur_tid)
                return
            if cmd_head == "/history":
                hist = _cs_mgr().list_history_sessions("daily-bot", cid)
                if not hist:
                    tg_send(cid, "📭 تاریخچه بسته‌شده‌ای موجود نیست.", thread_id=cur_tid)
                else:
                    btns = [[{"text": f"{'❄️ ' if h['archived'] else '📁 '}{h['code']} · {h['title'][:18]}", "callback_data": f"tab:reopen:{h['code']}"}] for h in hist]
                    tg_send(cid, "📜 <b>تاریخچه نشست‌های بسته‌شده</b> (برای بازگشایی کلیک کنید):", reply_markup={"inline_keyboard": btns}, thread_id=cur_tid)
                return
            if cmd_head == "/new":
                nt = txt.split(None, 1)[1].strip() if len(txt.split(None, 1)) > 1 else ""
                if is_grp:
                    tname = nt or f"تب {datetime.now(timezone.utc).strftime('%m%d-%H%M')}"
                    cr_t = tg_api("createForumTopic", {"chat_id": cid, "name": tname[:120]})
                    new_tid = int((cr_t.get("result") or {}).get("message_thread_id") or 0)
                    nr = _cs_mgr().new_tab_session("daily-bot", cid, title=tname, thread_id=new_tid, close_active=False)
                    tg_send(cid, f"🆕 تاپیک/تب <code>{nr['code']}</code> ساخته شد ({html.escape(nr['title'])}).", thread_id=new_tid or cur_tid)
                else:
                    nr = _cs_mgr().new_tab_session("daily-bot", cid, title=nt, close_active=False)
                    if nr.get("prev_cold_code"):
                        tg_send(cid, f"❄️ نشست قبلی (<code>{nr['prev_cold_code']}</code>) از آرشیو سرد باز شده بود:", reply_markup=_cold_confirm_kb(nr["prev_cold_code"]))
                    tg_send(cid, f"🆕 تب جدید <code>{nr['code']}</code> باز شد ({html.escape(nr['title'])}).")
                return
            if cmd_head == "/close":
                cr = _cs_mgr().close_active_tab("daily-bot", cid, thread_id=cur_tid)
                if not cr.get("ok"):
                    tg_send(cid, "📭 تب فعالی برای بستن وجود ندارد.", thread_id=cur_tid)
                else:
                    if is_grp and cur_tid > 0:
                        tg_api("closeForumTopic", {"chat_id": cid, "message_thread_id": cur_tid})
                        clean_nm = str(cr.get("title") or cr["code"]).lstrip("⚪ ").strip()
                        tg_api("editForumTopic", {"chat_id": cid, "message_thread_id": cur_tid, "name": f"⚪ {clean_nm}"[:120]})
                    msg_c = f"🔒 تب <code>{cr['code']}</code> بسته شد ({html.escape(cr.get('title', ''))})."
                    if cr.get("next_code"):
                        msg_c += f"\n📌 تب فعال بعدی: <code>{cr['next_code']}</code> ({html.escape(cr.get('next_title', ''))})"
                    tg_send(cid, msg_c, thread_id=cur_tid)
                return
            if cmd_head == "/branch":
                bt = txt.split(None, 1)[1].strip() if len(txt.split(None, 1)) > 1 else ""
                br = _cs_mgr().branch_tab_session("daily-bot", cid, title=bt, thread_id=cur_tid)
                tg_send(cid, f"🌿 شاخه جدید <code>{br['code']}</code> از <code>{br.get('parent_code') or '-'}</code> ساخته شد ({br['copied_messages']} پیام کپی شد).", thread_id=cur_tid)
                return
            if cmd_head == "/merge":
                parts_m = txt.split()[1:]
                if len(parts_m) < 2:
                    tg_send(cid, "⚠️ فرمت: <code>/merge &lt;کد۱&gt; &lt;کد۲&gt; [عنوان]</code>", thread_id=cur_tid)
                    return
                c1, c2 = parts_m[0], parts_m[1]
                mtitle = " ".join(parts_m[2:]).strip()
                mr = _cs_mgr().merge_tab_sessions("daily-bot", cid, [c1, c2], title=mtitle, thread_id=cur_tid)
                if not mr.get("ok"):
                    tg_send(cid, f"⚠️ {html.escape(mr.get('error', 'خطا در ادغام'))}", thread_id=cur_tid)
                else:
                    tg_send(cid, f"🔀 تب ادغام‌شده <code>{mr['code']}</code> ساخته شد ({', '.join(mr['merged_from'])} → {mr['total_messages']} پیام).", thread_id=cur_tid)
                return
            if cmd_head in ("/bug", "/dg"):
                kind = "bug" if cmd_head == "/bug" else "suggestion"
                body_t = txt.split(None, 1)[1].strip() if len(txt.split(None, 1)) > 1 else ""
                if not body_t:
                    tg_send(cid, f"⚠️ فرمت: <code>{cmd_head} &lt;متن&gt;</code>")
                    return
                ri = _issue_mgr().create_issue(kind, body_t, bot_token=_bot_token(), msg=msg)
                if ri.get("ok"):
                    it = ri["issue"]
                    tg_send(cid, f"✅ ثبت شد: <code>{it['id']}</code> ({'باگ' if kind=='bug' else 'پیشنهاد'} | تصاویر: {len(it['images'])})")
                else:
                    tg_send(cid, f"⚠️ خطا: {ri.get('error')}")
                return
            if cmd_head.startswith("/") and cmd_head not in APPROVED_COMMANDS:
                tg_send(cid, "ℹ️ دستور ناشناخته است. راهنمای کوتاه:\n/tabs /new /close /branch /merge /history /bug /dg")
                return

        if chat_type in ("group", "supergroup") and not _is_user_authorized(uid):
            return

        if uid == ADMIN_ID:
            if cmd_head in ("/start", "/admin"):
                tg_send(cid, "👋 سلام! پیام خود را مستقیم بفرستید.", thread_id=int(msg.get("message_thread_id") or 0))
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
            admin_models = ["oc/deepseek-v4.1-flash-free", "gemini-2.5-flash"]
            cur_tid = int(msg.get("message_thread_id") or 0)
            st_u = _cs_mgr().append_session_turn("daily-bot", cid, "user", txt, msg_id=msg.get("message_id", 0), thread_id=cur_tid)
            ctx_msgs = [{"role": "system", "content": DAILY_SYS_PROMPT}] + [{"role": m["role"], "content": m["content"]} for m in st_u.get("messages", [])[-10:]]
            llm = chat_completion("daily-bot-admin", ctx_msgs, models=admin_models)
            if llm.get("ok"):
                sr = tg_send(cid, html.escape(llm["reply"]), thread_id=cur_tid)
                st_b = _cs_mgr().append_session_turn("daily-bot", cid, "assistant", llm["reply"], msg_id=sr.get("message_id", 0) or 0, thread_id=cur_tid)
                if st_b.get("resumed_from_cold") and st_b.get("cold_turns_after_resume", 0) >= 3:
                    tg_send(cid, f"❄️ این نشست (<code>{st_b['code']}</code>) از آرشیو سرد باز شده:", reply_markup=_cold_confirm_kb(st_b["code"]))
            else:
                tg_send(cid, f"⚠️ {html.escape(llm.get('error', 'خطای نامشخص'))}")
            return

        if cmd_head == "/start":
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

        models = ["oc/deepseek-v4.1-flash-free", "gemini-2.5-flash"]
        st_u = _cs_mgr().append_session_turn("daily-bot", cid, "user", txt, msg_id=msg.get("message_id", 0))
        ctx_msgs = [{"role": "system", "content": DAILY_SYS_PROMPT}] + [{"role": m["role"], "content": m["content"]} for m in st_u.get("messages", [])[-10:]]
        llm = chat_completion("public-bot", ctx_msgs, models=models)
        if not llm.get("ok"):
            tg_send(cid, f"⚠️ {html.escape(llm.get('error', 'پاسخ‌گویی موقتاً ناموفق بود.'))}")
            return

        sres = tg_send(cid, html.escape(llm["reply"]))
        if sres.get("ok"):
            st_b = _cs_mgr().append_session_turn("daily-bot", cid, "assistant", llm["reply"], msg_id=sres.get("message_id", 0) or 0)
            if st_b.get("resumed_from_cold") and st_b.get("cold_turns_after_resume", 0) >= 3:
                tg_send(cid, f"❄️ این نشست (<code>{st_b['code']}</code>) از آرشیو سرد باز شده:", reply_markup=_cold_confirm_kb(st_b["code"]))
            reg_call("/consume", {"tg_id": uid, "amount": 1})
    except Exception as e:
        log_event("ERROR", "process_update_crash", uid=uid, error=str(e))
        notify_uac("daily-bot", "خطای کارگزار", str(e))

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
            self._send(200, json.dumps({"ok": True, "role": "daily", "port": PORT}).encode())
            return
        self._send(404)

    def do_POST(self):
        is_storage = self.path.startswith("/storage-bot")
        expected_sec = _storage_webhook_secret() if is_storage else _webhook_secret()
        got_sec = (self.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
        if expected_sec and not hmac.compare_digest(got_sec, expected_sec):
            log_event("WARN", "invalid_webhook_secret", route="storage" if is_storage else "daily")
            self._send(403, b'{"ok":false}')
            return
        try:
            ln = int(self.headers.get("Content-Length") or 0)
            upd = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
        except Exception:
            self._send(400, b'{"ok":false,"error":"invalid_json"}')
            return

        self._send(200, b'{"ok":true}')
        EXECUTOR.submit(process_update, upd, "storage" if is_storage else "daily")

if __name__ == "__main__":
    log_event("INFO", "daily_bot_started", port=PORT)
    ThreadingHTTPServer((HOST, PORT), WebhookHandler).serve_forever()
