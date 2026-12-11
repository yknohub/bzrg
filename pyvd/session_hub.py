import html, json, os, shutil, sqlite3, subprocess, sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")
EXPORT_DIR = Path("/srv/bzrg/teams/atsh/history/exports/sessions")
PUBLIC_BASE = "https://0m.ykno.ir/uac/export"
def _sign_export_url(fname: str, ttl: int = 86400) -> str:
    import hmac as _hm, hashlib as _hl, secrets as _sec, time as _tm
    kf = Path("/srv/bzrg/teams/atsh/history/.export_hmac.key")
    if not kf.exists():
        kf.write_text(_sec.token_hex(32), encoding="utf-8")
        os.chmod(kf, 0o600)
    exp = int(_tm.time()) + ttl
    sig = _hm.new(kf.read_text(encoding="utf-8").strip().encode(), f"{fname}:{exp}".encode(), _hl.sha256).hexdigest()[:24]
    return f"{PUBLIC_BASE}?f={fname}&exp={exp}&sig={sig}"

BOT_TEAM_MAP = {
    "uac": ["uac"],
    "codr-bot": ["muss"],
    "blendr-bot": ["prism"],
    "Blendr": ["prism"],
    "feynr-bot": ["intel", "feynman"],
    "muss-spokesperson": ["muss"],
    "nuls-spokesperson": ["nuls"],
    "crawlr-bot": ["nuls", "intel"],
}

def _db():
    UAC_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(UAC_DB)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS unified_sessions (
            session_id TEXT PRIMARY KEY,
            title TEXT,
            primary_bot TEXT,
            teams_json TEXT,
            status TEXT DEFAULT 'ACTIVE',
            msg_count INTEGER DEFAULT 0,
            messages_json TEXT DEFAULT '[]',
            tg_msg_ids_json TEXT DEFAULT '[]',
            created_at TEXT,
            updated_at TEXT
        )
    """)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(unified_sessions)").fetchall()}
    if "session_type" not in cols:
        conn.execute("ALTER TABLE unified_sessions ADD COLUMN session_type TEXT DEFAULT 'knowledge'")
    conn.commit()
    return conn


def classify_session_type(primary_bot: str, text: str) -> str:
    t = (text or "").strip().lower()
    if primary_bot == "uac" or any(t.startswith(p) for p in ("/n_", "/l_", "/log", "/debug", "/status", "/selftest", "/routes", "/dbugr")):
        return "system_ops"
    if any(k in t for k in ("منو", "لاگ", "نوتیف", "باگ سیستم", "ریستارت", "پنل")):
        return "system_ops"
    return "knowledge"

def get_or_create_session(bot_name: str, user_text: str = "", teams: list = None) -> dict:
    conn = _db()
    row = conn.execute(
        "SELECT * FROM unified_sessions WHERE primary_bot=? AND status='ACTIVE' ORDER BY updated_at DESC LIMIT 1",
        (bot_name,)
    ).fetchone()
    now_iso = datetime.now(TEHRAN_TZ).isoformat()
    if row:
        d = dict(row)
        cur_teams = set(json.loads(d["teams_json"] or "[]"))
        if teams:
            cur_teams.update(teams)
        conn.execute(
            "UPDATE unified_sessions SET teams_json=?, updated_at=? WHERE session_id=?",
            (json.dumps(sorted(cur_teams)), now_iso, d["session_id"])
        )
        conn.commit()
        conn.close()
        d["teams"] = sorted(cur_teams)
        return d

    yymmdd = datetime.now(TEHRAN_TZ).strftime("%y%m%d")
    prefix = bot_name[0].upper() if bot_name else "S"
    cnt = conn.execute("SELECT COUNT(*) FROM unified_sessions WHERE session_id LIKE ?", (f"{yymmdd}{prefix}%",)).fetchone()[0] + 1
    sid = f"{yymmdd}{prefix}{cnt:03d}"
    title = (user_text.strip()[:42] + "...") if len(user_text.strip()) > 42 else (user_text.strip() or f"نشست {bot_name}")
    init_teams = sorted(set((teams or []) + BOT_TEAM_MAP.get(bot_name, [bot_name])))
    conn.execute(
        "INSERT INTO unified_sessions (session_id, title, primary_bot, teams_json, status, msg_count, messages_json, tg_msg_ids_json, created_at, updated_at) VALUES (?, ?, ?, ?, 'ACTIVE', 0, '[]', '[]', ?, ?)",
        (sid, title, bot_name, json.dumps(init_teams), now_iso, now_iso)
    )
    conn.commit()
    conn.close()
    return {"session_id": sid, "title": title, "primary_bot": bot_name, "teams": init_teams, "status": "ACTIVE", "msg_count": 0}

def append_message(sid: str, sender: str, text: str, extra_team: str = None, tg_msg_id: int = None):
    conn = _db()
    row = conn.execute("SELECT * FROM unified_sessions WHERE session_id=?", (sid,)).fetchone()
    if not row:
        conn.close()
        return
    msgs = json.loads(row["messages_json"] or "[]")
    mids = json.loads(row["tg_msg_ids_json"] or "[]")
    now_iso = datetime.now(TEHRAN_TZ).isoformat()
    msgs.append({"ts": now_iso, "sender": sender, "text": text})
    if tg_msg_id:
        mids.append(int(tg_msg_id))
    teams = set(json.loads(row["teams_json"] or "[]"))
    if extra_team:
        teams.add(extra_team)
    conn.execute(
        "UPDATE unified_sessions SET msg_count=?, messages_json=?, tg_msg_ids_json=?, teams_json=?, updated_at=? WHERE session_id=?",
        (len(msgs), json.dumps(msgs, ensure_ascii=False), json.dumps(mids), json.dumps(sorted(teams)), now_iso, sid)
    )
    conn.commit()
    conn.close()

def pop_tg_msg_ids_for_cleanup(sid: str) -> list:
    """فقط آی‌دی پیام‌های چت تلگرام را برمی‌گرداند تا صفحه چت تمیز شود؛ دیتابیس سرور دست‌نخورده می‌ماند."""
    conn = _db()
    row = conn.execute("SELECT tg_msg_ids_json FROM unified_sessions WHERE session_id=?", (sid,)).fetchone()
    mids = json.loads(row["tg_msg_ids_json"] or "[]") if row else []
    conn.execute("UPDATE unified_sessions SET tg_msg_ids_json='[]' WHERE session_id=?", (sid,))
    conn.commit()
    conn.close()
    return mids

def rename_session(sid: str, new_title: str):
    conn = _db()
    conn.execute("UPDATE unified_sessions SET title=? WHERE session_id=?", (new_title.strip()[:80], sid))
    conn.commit()
    conn.close()

def verify_export_url(fname: str, exp: int, sig: str) -> bool:
    import hmac as _hm, hashlib as _hl, time as _tm
    if int(_tm.time()) > int(exp):
        return False
    kf = Path("/srv/bzrg/teams/atsh/history/.export_hmac.key")
    if not kf.exists():
        return False
    expected = _hm.new(kf.read_text(encoding="utf-8").strip().encode(), f"{fname}:{int(exp)}".encode(), _hl.sha256).hexdigest()[:24]
    return _hm.compare_digest(expected, str(sig))


def _push_reader_to_pages_private(sid: str, reader_html: str) -> str:
    try:
        for p_ins in ("/srv/bzrg/teams/atsh/swp", "/srv/bzrg/teams/atsh/swp/funcs"):
            if p_ins not in sys.path:
                sys.path.insert(0, p_ins)
        from swp_lifecycle import ensure_repo_and_push
        pdir = Path("/srv/bzrg/pyvd/pages_private")
        sdir = pdir / "s" / sid
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "index.html").write_text(reader_html, encoding="utf-8")
        res = ensure_repo_and_push("gh_main", "bzrg-pages-private", pdir, f"export session {sid}")
        if res and not str(res).startswith("ERROR"):
            return f"https://are.ykno.ir/s/{sid}"
    except Exception:
        pass
    return ""

def export_session_all_formats(sid: str) -> dict:
    """تولید خروجی چهارگانه: صفحه ریدر وب/تلگرام (HTML)، فایل PDF، مارک‌داون (MD) و JSON"""
    conn = _db()
    row = conn.execute("SELECT * FROM unified_sessions WHERE session_id=?", (sid,)).fetchone()
    conn.close()
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    if not row:
        return {}

    msgs = json.loads(row["messages_json"] or "[]")
    teams = json.loads(row["teams_json"] or "[]")
    title = row["title"] or sid

    # 1. خروجی JSON
    json_path = EXPORT_DIR / f"session_{sid}.json"
    json_path.write_text(json.dumps({
        "session_id": sid, "title": title, "primary_bot": row["primary_bot"],
        "teams": teams, "status": row["status"], "messages": msgs
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    # 2. خروجی Markdown
    md_path = EXPORT_DIR / f"session_{sid}.md"
    md_lines = [
        f"# 🗂️ آرشیو مکالمه: {title}",
        f"- **شناسه نشست:** `/s_{sid}` | **بات میزبان:** `{row['primary_bot']}`",
        f"- **تیم‌های درگیر:** `{', '.join(teams)}` | **وضعیت:** `{row['status']}`",
        "---",
        ""
    ]
    for m in msgs:
        md_lines.append(f"### [{m['ts'][11:16]}] {m['sender']}\n{m['text']}\n")
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    # 3. صفحه Reader View (مناسب Instant View و مرورگر داخلی تلگرام)
    html_path = EXPORT_DIR / f"session_{sid}.html"
    cards_html = []
    for m in msgs:
        cards_html.append(
            f"<article style='background:#18222d;padding:14px 18px;border-radius:12px;margin-bottom:12px;border-right:4px solid #3ea6ff'>"
            f"<div style='font-size:12px;color:#8ab4f8;margin-bottom:6px'><b>{html.escape(m['sender'])}</b> • {html.escape(m['ts'][11:16])}</div>"
            f"<div style='white-space:pre-wrap;line-height:1.7;font-size:15px'>{html.escape(m['text'])}</div></article>"
        )
    reader_html = f"""<!DOCTYPE html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} (/s_{sid})</title></head>
<body style="background:#0e1621;color:#e8eaed;font-family:Tahoma,sans-serif;max-width:740px;margin:24px auto;padding:0 16px">
<header style="border-bottom:1px solid #2b3948;padding-bottom:14px;margin-bottom:20px">
<h1 style="font-size:20px;margin:0 0 8px">{html.escape(title)}</h1>
<div style="font-size:13px;color:#9aa0a6">شناسه: <code>/s_{sid}</code> | بات: <code>{html.escape(row['primary_bot'])}</code> | تیم‌ها: <code>{html.escape(', '.join(teams))}</code></div>
</header>
{''.join(cards_html)}
</body></html>"""
    html_path.write_text(reader_html, encoding="utf-8")

    # 4. تبدیل به PDF (در صورت نصب بودن weasyprint یا wkhtmltopdf یا reportlab)
    pdf_path = EXPORT_DIR / f"session_{sid}.pdf"
    if shutil.which("wkhtmltopdf"):
        subprocess.run(["wkhtmltopdf", "--encoding", "utf-8", str(html_path), str(pdf_path)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Manual xref-hardcoded PDF removed; only wkhtmltopdf generates PDF

    return {
        "reader_url": _push_reader_to_pages_private(sid, reader_html) or _sign_export_url(f"session_{sid}.html"),
        "pdf": str(pdf_path) if pdf_path.exists() else "",
        "md": str(md_path),
        "json": str(json_path),
    }

def close_session_and_report(sid: str) -> tuple:
    conn = _db()
    now_iso = datetime.now(TEHRAN_TZ).isoformat()
    conn.execute("UPDATE unified_sessions SET status='CLOSED', updated_at=? WHERE session_id=?", (now_iso, sid))
    conn.commit()
    row = conn.execute("SELECT * FROM unified_sessions WHERE session_id=?", (sid,)).fetchone()

    week_ago = (datetime.now(TEHRAN_TZ) - timedelta(days=7)).isoformat()
    week_rows = conn.execute("SELECT primary_bot, teams_json FROM unified_sessions WHERE created_at >= ?", (week_ago,)).fetchall()
    conn.close()

    total_week = len(week_rows)
    by_bot = {}
    by_team = {"muss": 0, "nuls": 0, "uac": 0}
    for r in week_rows:
        b = r["primary_bot"]
        by_bot[b] = by_bot.get(b, 0) + 1
        for t in json.loads(r["teams_json"] or "[]"):
            if t in by_team:
                by_team[t] += 1

    exports = export_session_all_formats(sid)
    teams_list = json.loads(row["teams_json"] or "[]") if row else []
    bot_stats = " | ".join(f"{k}: {v}" for k, v in by_bot.items()) or "-"
    reader_link = exports.get("reader_url", "")
    txt = (
        f"🏁 <b>[پایان نشست • <code>/s_{sid}</code>]</b>\n"
        f"🏷 <b>عنوان:</b> {row['title'] if row else sid}\n"
        f"📍 <b>مانیتورینگ تیم‌ها:</b> <code>{', '.join(teams_list)}</code> (ذخیره یکتا در سرور)\n"
        f"📖 <b>لینک ریدر تلگرام:</b> <a href=\"{reader_link}\">مشاهده صفحه خوانا</a>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📊 <b>آمار مکالمات این هفته:</b>\n"
        f"• کل نشست‌های هفته: <b>{total_week}</b>\n"
        f"• به تفکیک بات‌ها: <code>{bot_stats}</code>\n"
        f"• سهم مانیتورینگ تیم‌ها: موسز (<code>{by_team['muss']}</code>) | نالز (<code>{by_team['nuls']}</code>) | UAC (<code>{by_team['uac']}</code>)\n\n"
        f"⚙️ <b>گزینه‌های مدیریت این چت:</b>"
    )
    kb = {"inline_keyboard": [
        [
            {"text": "📄 دریافت فایل PDF", "callback_data": f"ses:export:{sid}:pdf"},
            {"text": "📖 باز کردن ریدر", "url": reader_link} if reader_link else {"text": "📝 فایل MD", "callback_data": f"ses:export:{sid}:md"},
        ],
        [
            {"text": "📝 MD + 📦 JSON", "callback_data": f"ses:export:{sid}:json"},
            {"text": "✏️ تغییر عنوان", "callback_data": f"ses:rename:{sid}"},
        ],
        [
            {"text": "🧹 پاکسازی صفحه چت تلگرام", "callback_data": f"ses:clean:{sid}"},
        ]
    ]}
    return txt, kb


def build_cross_bot_handoff_card(sid: str, target_team: str) -> str:
    """کارت اطلاع‌رسانی برای بات تیم مقابل بدون جابه‌جا کردن چت کاربر"""
    conn = _db()
    row = conn.execute("SELECT * FROM unified_sessions WHERE session_id=?", (sid,)).fetchone()
    conn.close()
    if not row:
        return ""
    status_fa = "🟢 در حال انجام" if row["status"] == "ACTIVE" else "🏁 بسته شده"
    return (
        f"🔗 <b>[اطلاع‌رسانی نشست مشترک • <code>/s_{sid}</code>]</b>\n"
        f"🏷 <b>عنوان:</b> {row['title']}\n"
        f"📍 <b>بات میزبان مکالمه:</b> <code>{row['primary_bot']}</code> (تیم شما: <code>{target_team}</code>)\n"
        f"📌 <b>وضعیت فعلی:</b> {status_fa} | <b>تعداد پیام‌ها:</b> {row['msg_count']}\n"
        f"ℹ️ <i>این مکالمه به‌صورت یکتا در سرور ذخیره شده، در آمار مانیتورینگ تیم شما لحاظ می‌شود و نیازی به تغییر بات نیست.</i>"
    )


def create_new_session(bot_name: str, user_text: str = "", teams: list = None) -> dict:
    conn = _db()
    now_iso = datetime.now(TEHRAN_TZ).isoformat()
    conn.execute(
        "UPDATE unified_sessions SET status='CLOSED', updated_at=? WHERE primary_bot=? AND status='ACTIVE'",
        (now_iso, bot_name)
    )
    conn.commit()
    conn.close()
    return get_or_create_session(bot_name, user_text, teams)

def list_sessions(bot_name: str = None, limit: int = 10) -> list:
    conn = _db()
    if bot_name:
        rows = conn.execute(
            "SELECT session_id, title, primary_bot, status, msg_count, created_at, updated_at FROM unified_sessions WHERE primary_bot=? ORDER BY updated_at DESC LIMIT ?",
            (bot_name, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT session_id, title, primary_bot, status, msg_count, created_at, updated_at FROM unified_sessions ORDER BY updated_at DESC LIMIT ?",
            (limit,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_session_detail(sid: str) -> dict:
    conn = _db()
    row = conn.execute("SELECT * FROM unified_sessions WHERE session_id=?", (sid,)).fetchone()
    conn.close()
    if not row:
        return {}
    d = dict(row)
    d["messages"] = json.loads(d.get("messages_json") or "[]")
    d["teams"] = json.loads(d.get("teams_json") or "[]")
    return d

def resume_session(sid: str, bot_name: str) -> dict:
    conn = _db()
    now_iso = datetime.now(TEHRAN_TZ).isoformat()
    conn.execute(
        "UPDATE unified_sessions SET status='CLOSED', updated_at=? WHERE primary_bot=? AND status='ACTIVE' AND session_id!=?",
        (now_iso, bot_name, sid)
    )
    conn.execute(
        "UPDATE unified_sessions SET status='ACTIVE', updated_at=? WHERE session_id=?",
        (now_iso, sid)
    )
    conn.commit()
    row = conn.execute("SELECT * FROM unified_sessions WHERE session_id=?", (sid,)).fetchone()
    conn.close()
    return dict(row) if row else {}
