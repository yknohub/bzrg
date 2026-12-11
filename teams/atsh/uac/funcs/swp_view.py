import json, shutil, sqlite3, sys
from pathlib import Path

UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")
LAST_ORPHANS_FILE = Path("/srv/bzrg/teams/atsh/swp/compiled/last_orphans.json")

if "/srv/bzrg/teams/atsh/swp" not in sys.path:
    sys.path.insert(0, "/srv/bzrg/teams/atsh/swp")
if "/srv/bzrg/teams/atsh/swp/funcs" not in sys.path:
    sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")


def render_swp_panel(notice: str = "") -> tuple:
    du = shutil.disk_usage("/")
    disk_pct = round((du.used / du.total) * 100, 1)
    free_gb = round(du.free / (1024**3), 2)

    conn = sqlite3.connect(UAC_DB)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS swp_backup_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        week_tag TEXT NOT NULL,
        bot_scope TEXT NOT NULL DEFAULT 'all',
        repo_history TEXT NOT NULL,
        repo_knowledge TEXT NOT NULL,
        sql_shard TEXT NOT NULL,
        md_count INTEGER DEFAULT 0,
        status TEXT NOT NULL
    )""")
    rows = conn.execute(
        "SELECT week_tag, repo_history, repo_knowledge, sql_shard, md_count, status, ts FROM swp_backup_ledger ORDER BY id DESC LIMIT 6"
    ).fetchall()
    conn.close()

    lines = [
        "📦 <b>[سپ · دفتر کل و انبارهٔ فایل‌ها]</b>",
        f"💾 <b>وضعیت دیسک سرور:</b> {disk_pct}% پر ({free_gb} GB آزاد)",
        "⏱ <b>چرخه خودکار:</b> پایش بی‌صاحب ۰۶:۰۰ | مرور یکشنبه ۲۱:۰۰ | جاروب‌گر یکشنبه ۲۲:۰۰",
        ""
    ]
    if rows:
        lines.append("🗂 <b>آخرین گزارش‌های آپلود هفتگی:</b>")
        for w, rh, rk, sq, mdc, st, ts in rows:
            lines.append(f"• هفته <code>{w}</code> | {mdc} چت MD | شارد: <code>{sq}</code>")
            lines.append(f"  🔗 تاریخچه: {rh}")
            lines.append(f"  🧠 دانش بهینه: {rk}")
    else:
        lines.append("ℹ️ هنوز رکورد بکاپ هفتگی در جدول ثبت نشده است (با دکمه زیر همین الان اجرا کن).")

    kb = {
        "inline_keyboard": [
            [{"text": "🚀 اجرای بکاپ هفتگی فوری (MD + SQL)", "callback_data": "uac:swp:run_weekly"}],
            [{"text": "🧹 چک اضطراری دیسک و انتقال به Drive", "callback_data": "uac:swp:run_hourly"}],
            [
                {"text": "🔍 جستجوی فایل‌ها", "callback_data": "uac:swp:query"},
                {"text": "📂 فایل‌های بی‌شناسنامه", "callback_data": "uac:swp:orphans"},
            ],
            [{"text": "🧽 اجرای آزمایشی جاروب‌گر (Dry-Run)", "callback_data": "uac:swp:janitor_dry"}],
            [{"text": "🔄 بروزرسانی پنل", "callback_data": "uac:swp:home"}, {"text": "🏠 خانه", "callback_data": "uac:home"}]
        ]
    }
    if notice:
        lines.insert(0, f"ℹ️ {notice}\n")
    return "\n".join(lines), kb


def _fa_num(n: int) -> str:
    return str(n).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))

def render_swp_orphans(notice: str = "", page: int = 1) -> tuple:
    from swp_orphan_scan import scan_orphans
    res = scan_orphans()
    top10 = res.get("top10", [])[:10]
    LAST_ORPHANS_FILE.parent.mkdir(parents=True, exist_ok=True)
    LAST_ORPHANS_FILE.write_text(json.dumps(top10, ensure_ascii=False), encoding="utf-8")

    page = 2 if page == 2 and len(top10) > 5 else 1
    start = 0 if page == 1 else 5
    end = min(len(top10), start + 5)

    total_mb = round(res.get("total_bytes", 0) / (1024 * 1024), 2)
    lines = [
        f"📂 <b>[فایل‌های بی‌شناسنامه سِپ (صفحه {_fa_num(page)}/۲)]</b>",
        f"• کل یافت‌شده: <b>{res.get('total_orphans', 0)}</b> فایل ({total_mb} MB)",
        ""
    ]
    btns = []
    if not top10:
        lines.append("✅ هیچ فایل بی‌شناسنامه‌ای یافت نشد.")
    else:
        btns.append([
            {"text": "📝ثبت", "callback_data": "uac:noop"},
            {"text": "🏷دسته", "callback_data": "uac:noop"},
            {"text": "🗑حذف", "callback_data": "uac:noop"},
            {"text": "☣️قرنطینه", "callback_data": "uac:noop"},
        ])
        lines.append(f"<b>موارد {_fa_num(start+1)} تا {_fa_num(end)} از ۱۰ فایل سنگین‌تر:</b>")
        for idx in range(start, end):
            num_fa = _fa_num(idx + 1)
            item = top10[idx]
            mb = round(item["size_bytes"] / (1024 * 1024), 2)
            lines.append(f"{num_fa}. <code>{item['name']}</code> ({mb} MB) | پیشنهاد: <b>{item.get('proposed_category', 'other')}</b>")
            btns.append([
                {"text": f"📝{num_fa}", "callback_data": f"uac:swp:orp_reg:{idx}"},
                {"text": f"🏷{num_fa}", "callback_data": f"uac:swp:orp_cls_ok:{idx}"},
                {"text": f"🗑{num_fa}", "callback_data": f"uac:swp:orp_del:{idx}"},
                {"text": f"☣️{num_fa}", "callback_data": f"uac:swp:orp_qur:{idx}"},
            ])
    nav_row = []
    if page == 2:
        nav_row.append({"text": "◀️ ۱-۵", "callback_data": "uac:swp:orphans:1"})
    if page == 1 and len(top10) > 5:
        nav_row.append({"text": "۶-۱۰ ▶️", "callback_data": "uac:swp:orphans:2"})
    if nav_row:
        btns.append(nav_row)
    btns.append([{"text": "🔄 اسکن", "callback_data": f"uac:swp:orphans:{page}"}, {"text": "📦 پنل سِپ", "callback_data": "uac:swp:home"}])
    if notice:
        lines.insert(0, f"ℹ️ {notice}\n")
    return "\n".join(lines), {"inline_keyboard": btns}


def render_swp_query_results(q: str) -> tuple:
    from swp_ledger import query_cards
    rows = query_cards(query=q, limit=10)
    lines = [f"🔍 <b>[نتایج جستجوی شناسنامه فایل برای:</b> <code>{q}</code><b>]</b>\n"]
    if not rows:
        lines.append("یافت نشد.")
    else:
        for r in rows:
            mb = round((r.get("size_bytes") or 0) / (1024 * 1024), 2)
            url = r.get("dest_url") or "—"
            loc = r.get("current_location") or "local"
            lines.append(
                f"• <b>{r.get('category')}</b> | 🏷️ <code>{r.get('topic_class', 'sayer')}</code> | 📍 <code>{loc}</code> | {mb} MB | <code>{r.get('week_tag')}</code>\n"
                f"  مسیر: <code>{r.get('path')}</code>\n"
                f"  مقصد: {url}"
            )
    kb = {"inline_keyboard": [
        [{"text": "🔍 جستجوی جدید", "callback_data": "uac:swp:query"}, {"text": "📦 پنل SWP", "callback_data": "uac:swp:home"}]
    ]}
    return "\n".join(lines), kb
