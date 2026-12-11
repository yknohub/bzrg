import html, sqlite3
from datetime import datetime, timezone
from pathlib import Path

UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")

def log_notification(source: str, title: str, body_text: str, urgency: str = "normal", dav_note: str = "", status: str = "unread") -> int:
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(UAC_DB)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO uac_notifications_v2 (ts, urgency, source, title, body_text, dav_note, status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (now, urgency, source, title, body_text, dav_note, status, now)
    )
    nid = cur.lastrowid
    conn.commit()
    conn.close()
    return int(nid)

def bind_msg_to_notif(chat_id: int, message_id: int, notif_id: int):
    conn = sqlite3.connect(UAC_DB)
    conn.execute("INSERT OR REPLACE INTO notif_msg_map (chat_id, message_id, notif_id) VALUES (?, ?, ?)", (int(chat_id), int(message_id), int(notif_id)))
    conn.commit()
    conn.close()

def get_notif_by_reply(chat_id: int, reply_msg_id: int):
    conn = sqlite3.connect(UAC_DB)
    row = conn.execute("SELECT notif_id FROM notif_msg_map WHERE chat_id=? AND message_id=?", (int(chat_id), int(reply_msg_id))).fetchone()
    conn.close()
    return int(row[0]) if row else None

def update_notification_action(notif_id: int, status: str, operator_action: str, post_outcome: str = ""):
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(UAC_DB)
    conn.execute(
        "UPDATE uac_notifications_v2 SET status=?, operator_action=?, post_outcome=?, updated_at=? WHERE id=?",
        (status, operator_action, post_outcome, now, int(notif_id))
    )
    conn.commit()
    conn.close()

def get_notification(notif_id: int):
    conn = sqlite3.connect(UAC_DB)
    r = conn.execute(
        "SELECT id, ts, urgency, source, title, body_text, dav_note, status, operator_action, post_outcome, updated_at FROM uac_notifications_v2 WHERE id=?",
        (int(notif_id),)
    ).fetchone()
    conn.close()
    if not r:
        return None
    return {
        "id": r[0], "ts": r[1], "urgency": r[2], "source": r[3],
        "title": r[4], "body": r[5], "dav_note": r[6],
        "status": r[7], "action": r[8], "outcome": r[9], "updated_at": r[10]
    }

def render_notif_list_view(filter_mode: str = "all", page: int = 1) -> tuple:
    conn = sqlite3.connect(UAC_DB)
    # اگر جدول جدید خالی بود، رکوردهای قدیمی را برای نمایش یکپارچه همگام کن
    cnt = conn.execute("SELECT COUNT(*) FROM uac_notifications_v2").fetchone()[0]
    if cnt == 0:
        try:
            old_rows = conn.execute("SELECT id, ts, category, source, title, details, status FROM uac_notifications ORDER BY id DESC LIMIT 20").fetchall()
            for oid, ots, ocat, osrc, otit, odet, ost in old_rows:
                urg = "urgent" if ocat in ("approval", "alert", "urgent") else "normal"
                conn.execute(
                    "INSERT INTO uac_notifications_v2 (ts, urgency, source, title, body_text, status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (ots or datetime.now(timezone.utc).isoformat(), urg, osrc or "system", otit or "گزارش سیستم", odet or otit or "", ost or "unread", ots or datetime.now(timezone.utc).isoformat())
                )
            conn.commit()
        except Exception:
            pass

    where = ""
    params = []
    if filter_mode == "urgent":
        where = "WHERE urgency='urgent'"
    elif filter_mode == "normal":
        where = "WHERE urgency='normal'"

    total = conn.execute(f"SELECT COUNT(*) FROM uac_notifications_v2 {where}").fetchone()[0]
    offset = max(0, (page - 1) * 6)
    rows = conn.execute(
        f"SELECT id, ts, urgency, source, title, status FROM uac_notifications_v2 {where} ORDER BY id DESC LIMIT 6 OFFSET ?",
        (*params, offset)
    ).fetchall()
    conn.close()

    st_icons = {"unread": "🔵", "approved": "✅", "rejected": "❌", "scheduled": "📅", "done": "✔️"}
    lines = [
        f"🔔 <b>[مرکز نوتیفیکیشن‌ها و گزارش‌های سیستم]</b> (کل: {total} | صفحه {page})",
        "💡 <i>روی دستور آبی هر مورد (/ntf_...) بزن یا دکمه‌اش را لمس کن تا متن کامل باز شود و بتوانی رویش Reply کنی:</i>",
        ""
    ]
    item_btns = []
    if not rows:
        lines.append("📭 موردی در این دسته ثبت نشده است.")
    else:
        for nid, ts, urg, src, title, st in rows:
            u_ico = "🚨" if urg == "urgent" else "📋"
            s_ico = st_icons.get(st, "🔹")
            t_short = (ts or "")[11:16]
            safe_title = html.escape((title or "")[:55])
            lines.append(f"{s_ico} /ntf_{nid} | {u_ico} <b>{html.escape(src)}</b> ({t_short}): {safe_title}")
            item_btns.append({"text": f"🔍 باز کردن #{nid}", "callback_data": f"uac:ntf:open:{nid}"})

    kb_rows = [
        [
            {"text": "📋 همه", "callback_data": "uac:ntf:list:all"},
            {"text": "🚨 فوری / مجوزها", "callback_data": "uac:ntf:list:urgent"},
            {"text": "📅 قابل زمان‌بندی", "callback_data": "uac:ntf:list:normal"},
        ]
    ]
    for i in range(0, len(item_btns), 3):
        kb_rows.append(item_btns[i:i+3])
    kb_rows.append([
        {"text": "🔄 بروزرسانی", "callback_data": f"uac:ntf:list:{filter_mode}"},
        {"text": "🏠 خانه", "callback_data": "uac:home"}
    ])
    return "\n".join(lines), {"inline_keyboard": kb_rows}

def render_notif_detail_card(notif_id: int) -> tuple:
    item = get_notification(notif_id)
    if not item:
        return f"⚠️ نوتیفیکیشن با شناسه <code>#{notif_id}</code> پیدا نشد.", {"inline_keyboard": [[{"text": "🔙 لیست نوتیف‌ها", "callback_data": "uac:ntf:list:all"}]]}

    urg_lbl = "🚨 فوری / نیاز به تصمیم" if item["urgency"] == "urgent" else "📋 گزارش تحلیلی / قابل زمان‌بندی"
    lines = [
        f"📄 <b>[پرونده کامل نوتیفیکیشن #{item['id']}]</b>",
        f"• <b>دسته:</b> {urg_lbl}",
        f"• <b>منبع / ایجنت:</b> <code>{html.escape(item['source'])}</code>",
        f"• <b>زمان ثبت:</b> <code>{html.escape(item['ts'][:19])} UTC</code>",
        f"• <b>وضعیت فعلی:</b> <code>{html.escape(item['status'])}</code>",
        f"• <b>عنوان:</b> <b>{html.escape(item['title'])}</b>",
        "",
        "📝 <b>متن کامل و جزئیات مسیر:</b>",
        f"<blockquote>{html.escape(item['body'])}</blockquote>",
    ]
    if item["dav_note"]:
        lines.append(f"😈 <b>تحلیل DAV:</b> <i>{html.escape(item['dav_note'])}</i>")
    if item["action"]:
        lines.append(f"👤 <b>اکشن ثبت‌شده شما:</b> {html.escape(item['action'])}")
    if item["outcome"]:
        lines.append(f"⚙️ <b>نتیجه بعدی سیستم:</b> {html.escape(item['outcome'])}")

    lines.append("")
    lines.append("💬 <i>برای دستور دادن، سوال پرسیدن یا پلن چیدن روی این مورد، مستقیم روی همین پیام <b>Reply</b> کنید.</i>")

    kb = {
        "inline_keyboard": [
            [
                {"text": "✅ تایید / انجام شد", "callback_data": f"uac:ntf:act:{item['id']}:approved"},
                {"text": "📅 زمان‌بندی (Schedule)", "callback_data": f"uac:ntf:act:{item['id']}:scheduled"},
            ],
            [
                {"text": "🛠 ارجاع به Codr/dbugr", "callback_data": f"uac:ntf:act:{item['id']}:dispatch"},
                {"text": "❌ رد / بایگانی", "callback_data": f"uac:ntf:act:{item['id']}:rejected"},
            ],
            [
                {"text": "🔙 بازگشت به لیست نوتیف‌ها", "callback_data": "uac:ntf:list:all"},
                {"text": "🏠 خانه", "callback_data": "uac:home"},
            ]
        ]
    }
    return "\n".join(lines), kb
