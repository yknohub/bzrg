import json, re, sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
NTF_STORE = Path("/srv/bzrg/teams/atsh/history/notifications_history.json")
UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")

CAT_META = {
    "all": ("📋 همه", None),
    "A": ("🚨 بحرانی (A)", "A"),
    "P": ("🔐 مجوزها (P)", "P"),
    "S": ("📊 گزارش‌ها (S)", "S"),
    "I": ("ℹ️ خبری (I)", "I"),
}

def _classify_prio(urgency: str, source: str, title: str) -> str:
    u = (urgency or "").upper()
    s = (source or "").upper()
    t = (title or "").upper()
    if u in ("RED", "CRITICAL", "HIGH", "URGENT") or "ALERT" in t or "خط قرمز" in title or "باگ" in title:
        return "A"
    if u in ("ASK", "PERM", "APPROVAL") or "JIT" in s or "مجوز" in title or "تایید" in title:
        return "P"
    if "DAILY" in s or "DAV" in s or "SWP" in s or "گزارش" in title:
        return "S"
    return "I"

def _sync_from_db_and_logs() -> list:
    NTF_STORE.parent.mkdir(parents=True, exist_ok=True)
    items = []
    if NTF_STORE.exists():
        try:
            items = json.loads(NTF_STORE.read_text(encoding="utf-8"))
        except Exception:
            items = []

    known_raw = {x.get("raw_key") for x in items if x.get("raw_key")}


    comp_db = Path("/srv/bzrg/teams/atsh/history/uac_compiled.db")
    if comp_db.exists():
        try:
            cconn = sqlite3.connect(comp_db)
            cconn.row_factory = sqlite3.Row
            crows = cconn.execute("SELECT * FROM notifications ORDER BY ts DESC LIMIT 40").fetchall()
            for r in crows:
                rk = f"compiled_notif:{r['id']}"
                existing = next((x for x in items if x.get("raw_key") == rk), None)
                if existing:
                    existing["status"] = r["status"]
                    continue
                ts_str = str(r["ts"] or "")
                yymmdd = re.sub(r"[^0-9]", "", ts_str)[2:8]
                if len(yymmdd) != 6:
                    yymmdd = datetime.now(TEHRAN_TZ).strftime("%y%m%d")
                prio = "P" if r["category"] == "approval" else _classify_prio(r["status"], r["agent"], r["title"])
                day_seq = sum(1 for x in items if x.get("yymmdd") == yymmdd) + 1
                nid = f"{yymmdd}{prio}{day_seq:03d}"
                items.append({
                    "id": nid, "raw_key": rk, "yymmdd": yymmdd, "prio": prio,
                    "title": str(r["title"] or "درخواست"), "body": str(r["body"] or ""),
                    "agent": str(r["agent"] or "uac"), "target": str(r["target"] or "-"),
                    "status": str(r["status"] or "info"), "ref_id": str(r["ref_id"] or ""),
                    "time": ts_str[11:16] if len(ts_str) >= 16 else "",
                })
            cconn.close()
        except Exception:
            pass

    # 1. خواندن از uac_notifications_v2 با ستون‌های دقیق
    if UAC_DB.exists():
        try:
            conn = sqlite3.connect(UAC_DB)
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT * FROM uac_notifications_v2 ORDER BY id ASC").fetchall()
            for r in rows:
                rk = f"uac_notifications_v2:{r['id']}"
                if rk in known_raw:
                    continue
                ts_str = str(r["ts"] or "")
                yymmdd = re.sub(r"[^0-9]", "", ts_str)[2:8]
                if len(yymmdd) != 6:
                    yymmdd = datetime.now(TEHRAN_TZ).strftime("%y%m%d")
                title = str(r["title"] or "رویداد سیستمی")
                src = str(r["source"] or "UAC")
                urg = str(r["urgency"] or "normal")
                prio = _classify_prio(urg, src, title)
                day_seq = sum(1 for x in items if x.get("yymmdd") == yymmdd) + 1
                nid = f"{yymmdd}{prio}{day_seq:03d}"
                body_parts = [f"📡 <b>منبع:</b> <code>{src}</code> | <b>وضعیت:</b> <code>{r['status'] or 'new'}</code>"]
                if r["body_text"]:
                    body_parts.append(str(r["body_text"]))
                if r["dav_note"]:
                    body_parts.append(f"🧠 <b>یادداشت DAV:</b> {r['dav_note']}")
                items.append({
                    "id": nid,
                    "yymmdd": yymmdd,
                    "prio": prio,
                    "title": title[:80],
                    "body": "\n\n".join(body_parts),
                    "time": ts_str[11:16] if len(ts_str) >= 16 else ts_str,
                    "raw_key": rk
                })
                known_raw.add(rk)
            conn.close()
        except Exception:
            pass

    # 2. بازیابی تاریخچه قدیمی از فایل‌های گزارش DAV / dbugr / بکاپ‌ها در /srv/bzrg
    for log_dir in [Path("/srv/bzrg/state"), Path("/srv/bzrg/logs"), Path("/srv/bzrg/teams/atsh/dav")]:
        if not log_dir.exists():
            continue
        for f in sorted(log_dir.rglob("*.json")):
            if f.name in ("notifications_history.json", "mcp_vault.json", "swp_active_keys.json"):
                continue
            try:
                raw = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    for idx, entry in enumerate(raw):
                        if isinstance(entry, dict) and ("title" in entry or "summary" in entry):
                            rk = f"archive:{f.name}:{idx}"
                            if rk in known_raw:
                                continue
                            ts_s = str(entry.get("ts") or entry.get("date") or "")
                            yymmdd = re.sub(r"[^0-9]", "", ts_s)[2:8]
                            if len(yymmdd) != 6:
                                yymmdd = datetime.now(TEHRAN_TZ).strftime("%y%m%d")
                            ttl = str(entry.get("title") or entry.get("summary") or f.stem)
                            bdy = str(entry.get("body") or entry.get("body_text") or entry.get("details") or ttl)
                            prio = _classify_prio(str(entry.get("urgency", "")), f.stem, ttl)
                            day_seq = sum(1 for x in items if x.get("yymmdd") == yymmdd) + 1
                            items.append({
                                "id": f"{yymmdd}{prio}{day_seq:03d}",
                                "yymmdd": yymmdd,
                                "prio": prio,
                                "title": ttl[:80],
                                "body": bdy,
                                "time": ts_s[11:16] if len(ts_s) >= 16 else "آرشیو",
                                "raw_key": rk
                            })
                            known_raw.add(rk)
            except Exception:
                pass

    NTF_STORE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return list(reversed(items))

def render_notif_center(cat: str = "all", page: int = 1) -> tuple:
    all_items = _sync_from_db_and_logs()
    if cat in ("A", "P", "S", "I"):
        filtered = [x for x in all_items if x.get("prio") == cat]
    else:
        cat = "all"
        filtered = all_items

    per_page = 6
    total = len(filtered)
    max_pg = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(page, max_pg))
    chunk = filtered[(page - 1) * per_page : page * per_page]

    cat_label = CAT_META.get(cat, ("📋 همه", None))[0]
    lines = [
        f"🔔 <b>[مرکز نوتیفیکیشن‌ها • {cat_label}]</b> (کل: {total} | صفحه {page}/{max_pg})",
        "💡 <i>روی دستور آبی هر مورد بزنید تا جزئیات کامل باز شود:</i>",
        ""
    ]
    if not chunk:
        lines.append("<i>موردی در این دسته ثبت نشده است.</i>")
    else:
        for it in chunk:
            icon = {"A": "🔴", "P": "🟡", "S": "🔵", "I": "⚪"}.get(it.get("prio"), "⚪")
            pend_tag = " ⏳" if it.get("status") == "pending" else ""
            lines.append(f"{icon}{pend_tag} /n_{it['id']} | <b>{it['title']}</b> ({it.get('time', '')})")

    cnt_a = sum(1 for x in all_items if x.get("prio") == "A")
    cnt_p = sum(1 for x in all_items if x.get("prio") == "P")
    cnt_s = sum(1 for x in all_items if x.get("prio") == "S")
    cnt_i = sum(1 for x in all_items if x.get("prio") == "I")
    kb = [
        [
            {"text": ("✅ " if cat == "all" else "") + f"📋 همه ({len(all_items)})", "callback_data": "uac:notif:all:1"},
            {"text": ("✅ " if cat == "A" else "") + f"🚨 بحرانی (A: {cnt_a})", "callback_data": "uac:notif:A:1"},
            {"text": ("✅ " if cat == "P" else "") + f"🔐 مجوزها (P: {cnt_p})", "callback_data": "uac:notif:P:1"},
        ],
        [
            {"text": ("✅ " if cat == "S" else "") + f"📊 گزارش‌ها (S: {cnt_s})", "callback_data": "uac:notif:S:1"},
            {"text": ("✅ " if cat == "I" else "") + f"ℹ️ خبری (I: {cnt_i})", "callback_data": "uac:notif:I:1"},
        ]
    ]
    nav_row = []
    if page > 1:
        nav_row.append({"text": "⬅️ صفحه قبل", "callback_data": f"uac:notif:{cat}:{page-1}"})
    if page < max_pg:
        nav_row.append({"text": "صفحه بعد ➡️", "callback_data": f"uac:notif:{cat}:{page+1}"})
    if nav_row:
        kb.append(nav_row)

    kb.append([
        {"text": "🔄 بروزرسانی", "callback_data": f"uac:notif:{cat}:{page}"},
        {"text": "🏠 خانه", "callback_data": "uac:menu:home"}
    ])
    return "\n".join(lines), {"inline_keyboard": kb}

def render_notif_detail(nid: str) -> tuple:
    all_items = _sync_from_db_and_logs()
    target = next((x for x in all_items if x["id"].lower() == nid.lower()), None)
    if not target:
        return f"⚠️ نوتیفیکیشن با شناسه <code>/n_{nid}</code> یافت نشد.", {"inline_keyboard": [[{"text": "⬅️ مرکز نوتیف‌ها", "callback_data": "uac:notif:all:1"}]]}

    icon = {"A": "🔴 بحرانی (A)", "P": "🟡 مجوز (P)", "S": "🔵 گزارش سیستمی (S)", "I": "⚪ خبری (I)"}.get(target.get("prio"), "⚪")
    # Remove any embedded DAV text from Part 1 so Notification stays 100% pure
    raw_body = target.get("body", "")
    for marker in ("⚖️", "[تحلیل DAV]", "[پیش‌بینی DAV"):
        if marker in raw_body:
            raw_body = raw_body.split(marker, 1)[0].strip()

    txt = (
        f"📌 <b>[بخش ۱ · جزئیات خالص نوتیف <code>/n_{target['id']}</code>]</b>\n"
        f"🏷 <b>دسته:</b> {icon} | 🕒 <b>زمان:</b> <code>{target.get('time', '')}</code>\n"
        f"🤖 <b>منبع/ایجنت:</b> <code>{target.get('agent', target.get('source', '-'))}</code> | 🎯 <b>بخش:</b> <code>{target.get('target', '-')}</code>\n"
        f"📊 <b>وضعیت:</b> <code>{target.get('status', '-')}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>{target['title']}</b>\n\n"
        f"{raw_body}"
    )

    btns = []
    # Approval buttons if pending approval
    ref_id = target.get("ref_id") or ""
    if target.get("prio") == "P" and target.get("status") == "pending" and ref_id:
        btns.append([
            {"text": "✅ تایید اجرا", "callback_data": f"uac:approve:{ref_id}"},
            {"text": "❌ رد درخواست", "callback_data": f"uac:reject:{ref_id}"},
        ])

    # Part 2: 3 Preset Questions for DAV
    btns.append([{"text": "❓ چرا این رخ داد؟ (DAV)", "callback_data": f"uac:ndav:{target['id']}:why"}])
    btns.append([
        {"text": "❓ ریسک تایید/رد؟", "callback_data": f"uac:ndav:{target['id']}:risk"},
        {"text": "❓ راهکار دائمی؟", "callback_data": f"uac:ndav:{target['id']}:fix"},
    ])
    # Part 3: Full DAV Analysis
    btns.append([{"text": "⚖️ توضیحات کامل DAV دربارهٔ این نوتیف", "callback_data": f"uac:ndav:{target['id']}:full"}])
    btns.append([{"text": "⬅️ مرکز نوتیف‌ها", "callback_data": "uac:notif:all:1"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}])
    return txt, {"inline_keyboard": btns}


def render_notif_dav_answer(nid: str, mode: str = "full") -> tuple:
    import json, urllib.request
    all_items = _sync_from_db_and_logs()
    target = next((x for x in all_items if x["id"].lower() == nid.lower()), None)
    if not target:
        return f"⚠️ نوتیف <code>/n_{nid}</code> یافت نشد.", {"inline_keyboard": [[{"text": "⬅️ مرکز نوتیف‌ها", "callback_data": "uac:notif:all:1"}]]}

    q_map = {
        "why": "علت دقیق وقوع این رویداد/نوتیف چیست؟",
        "risk": "ریسک تایید یا رد کردن این مورد برای سرور و داده‌ها چیست؟",
        "fix": "بهترین راهکار دائمی برای جلوگیری از تکرار یا رفع ریشه‌ای این موضوع چیست؟",
        "full": "تحلیل کامل استراتژیک DAV (علت، اثر، ریسک و پیشنهاد اقدام) دربارهٔ این نوتیف را بنویس.",
    }
    question = q_map.get(mode, q_map["full"])

    # Fast DAV DB baseline
    from dav.funcs.advise import get_advice
    prio_to_risk = {"A": "RED", "P": "YELLOW", "S": "GREEN", "I": "GREEN"}.get(target.get("prio", "I"), "GREEN")
    dav_base = get_advice(prio_to_risk, target.get("target", "general"), True)

    answer = ""
    try:
        ep = Path("/srv/bzrg/teams/atsh/uac/.env")
        r9_key = ""
        if ep.exists():
            for l in ep.read_text(encoding="utf-8").splitlines():
                if l.startswith("R9_API_KEY="):
                    r9_key = l.split("=", 1)[1].strip()
        if r9_key:
            prompt = (
                f"به عنوان مشاور DAV در سیستم CCIL، به فارسی و کوتاه و دقیق فقط به این سوال درباره نوتیف زیر پاسخ بده:\n"
                f"سوال: {question}\n"
                f"شناسه نوتیف: /n_{target['id']} | عنوان: {target['title']}\n"
                f"متن نوتیف: {target.get('body', '')[:1000]}\n"
                f"پیشنهاد پایه DAV: {dav_base.get('mitigation', '')}"
            )
            req = urllib.request.Request(
                "http://127.0.77.1:7800/v1/chat/completions",
                data=json.dumps({"model": "ccil-governed", "messages": [{"role": "user", "content": prompt}], "max_tokens": 500, "temperature": 0.2}).encode("utf-8"),
                headers={"Authorization": f"Bearer {r9_key}", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=12) as r:
                answer = json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"]
    except Exception:
        answer = ""

    if not answer:
        answer = f"⚖️ {dav_base.get('mitigation', 'بررسی لاگ‌های سرویس مرتبط توصیه می‌شود.')}"

    txt = (
        f"⚖️ <b>[پاسخ DAV درباره <code>/n_{target['id']}</code>]</b>\n"
        f"❓ <i>{question}</i>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"{answer}"
    )
    kb = {"inline_keyboard": [
        [{"text": "⬅️ بازگشت به خود نوتیف", "callback_data": f"uac:notifdet:{target['id']}:all:1"}],
        [{"text": "📋 مرکز نوتیف‌ها", "callback_data": "uac:notif:all:1"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}],
    ]}
    return txt, kb


def render_notif_detail_v2(nid: str, cat: str = 'all', page: int = 1) -> tuple:
    return render_notif_detail(nid)
