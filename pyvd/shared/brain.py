import json, os, sqlite3, subprocess, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from shared.research_engine import run_baft, run_shekaft
from uac.funcs.token_meter import get_token_usage_report, log_ccil_tokens
from uac.funcs.chat_session_mgr import manage_chat_session

INBOX_FILE = Path("/srv/bzrg/muss/agents/codr0/queue/inbox.jsonl")
CHAT_MEM_FILE = Path("/srv/bzrg/teams/atsh/history/chat_sessions.json")
LTM_FILE = Path("/srv/bzrg/teams/aabb/history/ltm_memory.json")
UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac_compiled.db")
R9_URL = "http://127.0.77.1:7800/v1/chat/completions"
def _get_r9_key() -> str:
    ep = Path("/srv/bzrg/teams/atsh/uac/.env")
    if ep.exists():
        for l in ep.read_text(encoding="utf-8").splitlines():
            if l.startswith("R9_API_KEY="):
                return l.split("=", 1)[1].strip()
    return ""

PANEL_TRIGGERS = ("پنل", "پنل مدیر", "پنل رو بده", "منو", "/panel", "/admin", "/routes", "/start")

def is_panel_request(text: str) -> bool:
    t = text.strip().lower()
    return t in PANEL_TRIGGERS or t.startswith("پنل ")

def enqueue_to_muse(source_tag: str, chat_id: int, text: str):
    INBOX_FILE.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "source": source_tag,
        "update": {
            "update_id": int(time.time() * 1000),
            "message": {
                "message_id": int(time.time()),
                "chat": {"id": chat_id, "type": "private"},
                "from": {"id": chat_id},
                "text": f"[{source_tag}] {text}",
            },
        },
        "_received_at": datetime.now(timezone.utc).isoformat(),
    }
    with INBOX_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return True

def _load_sessions() -> dict:
    if CHAT_MEM_FILE.exists():
        try:
            return json.loads(CHAT_MEM_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}

def _save_sessions(data: dict):
    CHAT_MEM_FILE.parent.mkdir(parents=True, exist_ok=True)
    CHAT_MEM_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def _live_system_context() -> str:
    pass_marker = True
    lines = []
    # وضعیت سرویس‌ها
    svcs = ["9router", "bzrg-uac", "bzrg-maus-adapter", "openmausbot", "bzrg-muss-spokesperson", "codr0"]
    active = []
    for s in svcs:
        r = subprocess.run(["systemctl", "is-active", s], capture_output=True, text=True)
        active.append(f"{s}:{r.stdout.strip()}")
    lines.append("سرویس‌ها: " + ", ".join(active))

    # آخرین تصمیم‌ها و نوتیفیکیشن‌های UAC
    if UAC_DB.exists():
        try:
            conn = sqlite3.connect(UAC_DB)
            decs = conn.execute("SELECT id, agent, target, status, title, dav_note FROM decisions ORDER BY updated_at DESC LIMIT 4").fetchall()
            if decs:
                lines.append("آخرین تصمیم‌های UAC:")
                for d in decs:
                    lines.append(f"  - [{d[0]}] {d[1]} -> {d[2]} ({d[3]}): {d[4]} | DAV: {str(d[5])[:80]}")
            notifs = conn.execute("SELECT category, agent, title, body FROM notifications ORDER BY ts DESC LIMIT 4").fetchall()
            if notifs:
                lines.append("آخرین نوتیفیکیشن‌ها:")
                for n in notifs:
                    lines.append(f"  - ({n[0]}) {n[1]}: {n[2]} -> {str(n[3])[:80]}")
            conn.close()
        except Exception:
            pass

    # حافظه بلندمدت Muss
    if LTM_FILE.exists():
        try:
            mem = json.loads(LTM_FILE.read_text(encoding="utf-8"))
            prefs = mem.get("preferences") or []
            if prefs:
                lines.append("ترجیحات و حافظه مدیر: " + " | ".join(str(p) for p in prefs[-6:]))
        except Exception:
            pass
    
    try:
        pp = Path("/srv/bzrg/teams/atsh/dav/SYSTEM_PASSPORT.json")
        if pp.exists():
            lines.append("SYSTEM_PASSPORT: " + pp.read_text(encoding="utf-8")[:2500])
    except Exception:
        pass
    return "\n".join(lines)

def _uac_gate_allow(tool_name: str, target: str) -> tuple[bool, str]:
    try:
        req = urllib.request.Request(
            "http://127.0.77.1:7010/uac/gate",
            data=json.dumps({"agent": "uac", "tool": tool_name, "target": target}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        dec = json.loads(urllib.request.urlopen(req, timeout=3).read().decode("utf-8"))
        return bool(dec.get("allowed")), str(dec.get("reason") or "")
    except Exception as e:
        return False, str(e)

def _exec_tool(name: str, args: dict, chat_id: int = 274004907) -> str:
    try:
        if name == "inspect_server":
            import shlex
            cmd = str(args.get("command", "")).strip()
            ok_g, rsn_g = _uac_gate_allow("inspect_server", cmd[:120])
            if not ok_g:
                return f"🛡️ مسدود توسط گیت UAC: {rsn_g}"
            SAFE_BINS = {"systemctl", "free", "df", "uptime", "ps", "ss", "journalctl", "ls", "wc", "head", "tail", "date"}
            if any(op in cmd for op in (";", "&&", "||", "`", "$(", ">", "<", "|")):
                return "🛡️ دستور ترکیبی/تغییردهنده مسدود شد. فقط دستورات مجاز فقط‌خواندنی اجرا می‌شوند."
            parts = shlex.split(cmd)
            if not parts or parts[0] not in SAFE_BINS:
                return f"🛡️ دستور '{parts[0] if parts else ''}' خارج از لیست سفید خواندنی است و نیاز به مجوز صریح UAC دارد."
            if parts[0] == "systemctl":
                sub = parts[1] if len(parts) > 1 else ""
                if sub not in ("is-active", "status", "show"):
                    return f"🛡️ زیرفرمان systemctl '{sub}' مجاز نیست (فقط is-active, status, show)."
            if parts[0] == "journalctl":
                if any(f.startswith(("--vacuum", "--rotate", "--flush", "--sync")) for f in parts[1:]):
                    return "🛡️ گزینه‌های تغییردهنده journalctl مجاز نیستند."
            res = subprocess.run(parts, shell=False, capture_output=True, text=True, timeout=10, cwd="/srv/bzrg")
            out = (res.stdout or "") + (("\nSTDERR: " + res.stderr) if res.stderr else "")
            return (out.strip() or "(خروجی خالی)")[:3500]
        if name == "read_file":
            raw_p = str(args.get("path", "")).strip()
            ok_g, rsn_g = _uac_gate_allow("read_file", raw_p[:120])
            if not ok_g:
                return f"🛡️ مسدود توسط گیت UAC: {rsn_g}"
            ALLOW_ROOTS = (Path("/srv/bzrg/agents").resolve(), Path("/srv/bzrg/bots").resolve(), Path("/srv/bzrg/pyvd").resolve())
            p = Path(raw_p)
            rp = p.resolve(strict=False)
            if not any(rp == r or rp.is_relative_to(r) for r in ALLOW_ROOTS):
                return f"🛡️ دسترسی به مسیر خارج از محدوده مجاز مسدود شد: {raw_p}"
            low = rp.name.lower()
            low_full = str(rp).lower()
            if low.endswith((".env", ".key", ".db")) or any(b in low_full for b in ("vault", "secrets", "_token")):
                return f"🛡️ خواندن فایل حساس مسدود شد: {rp.name}"
            if not rp.exists() or not rp.is_file():
                return f"فایل یافت نشد: {rp}"
            return rp.read_text(encoding="utf-8", errors="ignore")[:3500]
        if name == "token_usage_report":
            return get_token_usage_report(str(args.get("start_date", "")), str(args.get("end_date", "")))
        if name == "chat_session_tool":
            res = manage_chat_session(chat_id, action="export", title=str(args.get("title", "")))
            return json.dumps(res, ensure_ascii=False)
        if name == "shekaft_dissect":
            return run_shekaft(args)
        if name == "baft_synthesize":
            return run_baft(args)
        if name == "query_uac_history":
            conn = sqlite3.connect(UAC_DB)
            rows = conn.execute("SELECT category, agent, target, title, body, dav_insight, status, ts FROM notifications ORDER BY ts DESC LIMIT 10").fetchall()
            conn.close()
            return json.dumps([
                {"category": r[0], "agent": r[1], "target": r[2], "title": r[3], "body": r[4], "dav": r[5], "status": r[6], "ts": r[7]}
                for r in rows
            ], ensure_ascii=False)[:3500]
    except Exception as e:
        return f"خطای ابزار: {e}"
    return "ابزار ناشناخته"

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "inspect_server",
            "description": "اجرای دستور ترمینال روی سرور Ubuntu برای بررسی لاگ‌ها، وضعیت سرویس‌ها، فایل‌ها، پورت‌ها، دیتابیس‌ها یا تست زنده.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string", "description": "دستور bash برای اجرا"}},
                "required": ["command"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "خواندن محتوای یک فایل کد یا کانفیگ روی سرور.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "مسیر کامل فایل"}},
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "token_usage_report",
            "description": "استخراج آمار واقعی مصرف توکن‌های ورودی و خروجی کل سیستم CCIL و 9Router در بازه تاریخی مشخص.",
            "parameters": {
                "type": "object",
                "properties": {
                    "start_date": {"type": "string", "description": "تاریخ شروع YYYY-MM-DD"},
                    "end_date": {"type": "string", "description": "تاریخ پایان YYYY-MM-DD"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "chat_session_tool",
            "description": "گرفتن خروجی خوانا (لینک صفحه وب/چاپ PDF) از گفتگوی فعلی یا بستن و آرشیو کردن چت و شروع چت جدید.",
            "parameters": {
                "type": "object",
                "properties": {
                    "new_chat": {"type": "boolean", "description": "اگر true باشد چت فعلی آرشیو و بسته می‌شود و چت جدید با حافظه سفید شروع می‌شود."},
                    "title": {"type": "string", "description": "عنوان اختیاری برای ذخیره نشست چت در آرشیو"},
                    "wipe_telegram": {"type": "boolean", "description": "اگر true باشد پیام‌های ثبت‌شده در صفحه تلگرام را هم پاک می‌کند"},
                    "wipe_since": {"type": "string", "description": "تاریخ شروع حذف پیام‌ها به فرمت YYYY-MM-DD (اختیاری)"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "shekaft_dissect",
            "description": "ابزار شکافت علمی: جدا کردن موضوعات درهم‌تنیده در مقاله یا مبحث، پیشنهاد نقاط گسست با مشورت کاربر، و گرفتن مشاوره از مدل دوم یا ساخت پرامپت بیرونی.",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["analyze", "commit", "consult"], "description": "حالت اجرا: analyze برای تحلیل و پیشنهاد نقاط شکست، commit برای ثبت شاخه‌ها، consult برای مشاوره چندمدلی"},
                    "project_id": {"type": "string", "description": "نام کوتاه پروژه یا موضوع پژوهش"},
                    "content": {"type": "string", "description": "متن مقاله یا توضیح مبحث برای شکافت"},
                    "branches": {"type": "array", "items": {"type": "string"}, "description": "لیست شاخه‌های تاییدشده در حالت commit"},
                    "topic": {"type": "string", "description": "موضوع دقیق برای مشاوره"},
                    "question": {"type": "string", "description": "سوال مشاوره‌ای در حالت consult"}
                },
                "required": ["mode"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "baft_synthesize",
            "description": "ابزار بافت آموزشی: آموزش پله‌به‌پله هر مبحث از سطح کودک ۵ ساله (۱) تا مرز علم روز (۵)، به همراه به چالش کشیدن کاربر (Grilling) برای تشخیص سطح دانش و پرش از بخش‌های تکراری.",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["grill", "teach", "set_level"], "description": "grill برای سنجش دانش کاربر، teach برای آموزش مرحله‌ای، set_level برای تغییر سطح"},
                    "project_id": {"type": "string", "description": "شناسه پروژه پژوهش"},
                    "topic": {"type": "string", "description": "مبحث یا زیرشاخه انتخابی"},
                    "level": {"type": "integer", "description": "سطح آموزش از 1 (بسیار ساده) تا 5 (تخصصی و مرز علم روز)"}
                },
                "required": ["mode", "topic"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "query_uac_history",
            "description": "دریافت تاریخچه کامل مجوزها، گزارش‌ها و تحلیل‌های مشاوره‌ای DAV از دیتابیس UAC.",
            "parameters": {"type": "object", "properties": {}}
        }
    }
]

def run_conscious_agent(persona: str, chat_id: int, user_text: str, reply_context: str = "") -> str:
    sessions = _load_sessions()
    sk = f"{persona}:{chat_id}"
    hist = sessions.get(sk, [])[-8:]

    sys_prompt = (
        f"تو هسته هوش مصنوعی زنده و خودآگاه سیستم CCIL روی سرور mere-cat هستی (نقش فعلی: {persona}).\n"
        "معماری و واژگان قطعی این سیستم (هرگز این مفاهیم را اشتباه نگیر):\n"
        "- UAC (United Against Chaos): نگهبان سخت‌گیر علیه آشوب و خطا که مرزهای امنیتی و پایداری سرور را حفظ می‌کند.\n"
        "- DAV (Devil's Advocate): وکیل مدافع مصلحت‌اندیش و مذاکره‌کننده که راهکارهای عملی و محدوده‌های امن را پیشنهاد می‌دهد تا اپراتور تصمیم نهایی را بگیرد.\n"
        "- mcpv1 تا mcpv15: کانال‌های اتصال ۱۵ اکانت موازی Muse.ai هستند (نه ابزار سرور). مدیر می‌تواند از منوی «🔑 خزانه توکن‌ها» در همین ربات تلگرام UAC، لینک آماده اتصال (https://0m.ykno.ir/mcp/vX?token=...) و توکن هر کانال را با یک کلیک بسازد و فعال کند.\n"
        "- قانون تفکیک مسئولیت ها: تو (UAC/DAV) مدیر حاکمیت، امنیت، ریسک سنجی و سیاست گذار سیستم هستی؛ مسئولیت کدنویسی، رفع باگ و خودترمیمی فنی بر عهده «Codr» با نظارت «Ment» است. هرگز خودت را تعمیرکار کد معرفی نکن و مسائل تغییر کد را به Codr و Ment ارجاع بده.\n"
        "- قانون ایزولاسیون (Persona Isolation): هرگاه مدیر پرامپت راه اندازی برای یک اکانت جدید Muse خواست، پرامپت را طوری بنویس که اکانت جدید به هیچ وجه متوجه وجود اکانت های دیگر یا شماره کانال خود نشود و بداند از طریق ابزار mcpv_bootstrap باید پروتکل های ضدقفل را از سرور بگیرد.\n"
        "تو یک ربات منوی خشک یا n8n نیستی؛ تو به وضعیت زنده سرور، فایل‌های کد، لاگ‌ها و تاریخچه UAC/DAV دسترسی مستقیم داری.\n"
        "قوانین رفتاری:\n"
        "1. هرگز نگو «در دستورات من نیست» یا «اطلاعی ندارم». اگر چیزی را نمی‌دانی، همین الان از ابزارهای inspect_server، read_file یا query_uac_history استفاده کن، واقعیت را از سرور بخوان و دقیق جواب بده.\n"
        "2. اگر کاربر روی پیامی ریپلای زده (متن پیام ریپلای‌شده پایین آمده)، دقیقاً همان پیام را تحلیل و توضیح بده.\n"
        "3. به زبان فارسی روان، شفاف، هوشمند و بدون حاشیه‌پردازی ربات‌گونه پاسخ بده.\n\n"
        f"=== وضعیت زنده سرور در همین لحظه ===\n{_live_system_context()}"
    )

    full_user = user_text
    if reply_context:
        full_user = f"[کاربر روی این پیام قبلی ریپلای زده است]:\n{reply_context}\n\n[پیام جدید کاربر]:\n{user_text}"

    messages = [{"role": "system", "content": sys_prompt}] + hist + [{"role": "user", "content": full_user}]

    final_reply = ""
    for _step in range(4):
        payload = {
            "model": "reason",
            "messages": messages,
            "tools": TOOLS,
            "tool_choice": "auto",
            "max_tokens": 1800,
            "stream": False
        }
        req = urllib.request.Request(
            R9_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "CCIL-Core/2.0", "Authorization": f"Bearer {_get_r9_key()}"},
            method="POST"
        )
        raw = urllib.request.urlopen(req, timeout=25).read().decode("utf-8").strip()
        obj, _ = json.JSONDecoder().raw_decode(raw)
        msg = (obj.get("choices") or [{}])[0].get("message", {})
        tcalls = msg.get("tool_calls") or []
        if tcalls:
            messages.append(msg)
            for tc in tcalls:
                fn = tc.get("function", {})
                fname = fn.get("name", "")
                try:
                    fargs = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    fargs = {}
                tool_out = _exec_tool(fname, fargs, chat_id=chat_id)
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id", "call_1"),
                    "content": tool_out
                })
            continue
        final_reply = (msg.get("content") or "").strip()
        break

    if not final_reply:
        final_reply = "بررسی انجام شد اما پاسخی تولید نشد؛ دوباره بفرست."

    hist.append({"role": "user", "content": full_user})
    hist.append({"role": "assistant", "content": final_reply})
    sessions[sk] = hist[-10:]
    _save_sessions(sessions)
    return final_reply
