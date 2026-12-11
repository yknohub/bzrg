import html, json, math
from datetime import datetime, timezone
from pathlib import Path
from .battery_tehran import TEHRAN_TZ
from .db import TEAMS, get_db

PER_PAGE = 8
OFFLOAD_DIR = Path("/srv/bzrg/teams/atsh/swp/offload/inbox")

def _fmt_tehran(ts_iso: str) -> str:
    try:
        dt = datetime.fromisoformat(ts_iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TEHRAN_TZ).strftime("%m-%d %H:%M:%S")
    except Exception:
        return ts_iso[11:19] if len(ts_iso) >= 19 else ts_iso

def _agent_team(ag: str) -> str:
    for tk, info in TEAMS.items():
        if ag in info["agents"]:
            return tk
    return "indep"

def render_logs(page: int = 1, notice: str = "", decision: str = "ALL"):
    dec = (decision or "ALL").upper()
    conn = get_db()
    dec_counts = {r[0]: r[1] for r in conn.execute("SELECT decision, COUNT(*) FROM gate_logs GROUP BY decision").fetchall()}
    all_cnt = sum(dec_counts.values())
    if dec != "ALL":
        total = conn.execute("SELECT COUNT(*) FROM gate_logs WHERE decision=?", (dec,)).fetchone()[0]
        total_pages = max(1, math.ceil(total / PER_PAGE))
        page = max(1, min(page, total_pages))
        offset = (page - 1) * PER_PAGE
        rows = conn.execute(
            "SELECT id, ts, actor, channel, perm, target, decision, reason FROM gate_logs WHERE decision=? ORDER BY id DESC LIMIT ? OFFSET ?",
            (dec, PER_PAGE, offset),
        ).fetchall()
    else:
        total = all_cnt
        total_pages = max(1, math.ceil(total / PER_PAGE))
        page = max(1, min(page, total_pages))
        offset = (page - 1) * PER_PAGE
        rows = conn.execute(
            "SELECT id, ts, actor, channel, perm, target, decision, reason FROM gate_logs ORDER BY id DESC LIMIT ? OFFSET ?",
            (PER_PAGE, offset),
        ).fetchall()
    conn.close()

    header = f"📜 <b>[گزارش مجوزهای گذشته]</b>\n📄 صفحه <b>{page}</b> از <b>{total_pages}</b> <i>(کل رکوردها: {total})</i>\n"
    if notice:
        header = f"{notice}\n\n" + header

    if not rows:
        lines = [header, "<i>هیچ لاگی ثبت نشده است.</i>"]
        kb = {"inline_keyboard": [[{"text": ("✅ " if dec=="ALL" else "") + f"همه ({all_cnt})", "callback_data": "uac:logs:1:ALL"},
        {"text": ("✅ " if dec=="ALLOWED" else "") + f"ALLOWED ({dec_counts.get('ALLOWED',0)})", "callback_data": "uac:logs:1:ALLOWED"},
        {"text": ("✅ " if dec=="DENIED" else "") + f"DENIED ({dec_counts.get('DENIED',0)})", "callback_data": "uac:logs:1:DENIED"}],
        [{"text": ("✅ " if dec=="ASK" else "") + f"ASK ({dec_counts.get('ASK',0)})", "callback_data": "uac:logs:1:ASK"},
        {"text": ("✅ " if dec=="JIT_GRANTED" else "") + f"JIT ({dec_counts.get('JIT_GRANTED',0)})", "callback_data": "uac:logs:1:JIT_GRANTED"},
        {"text": "🏠 خانه", "callback_data": "uac:menu:home"}]]}
        return "\n".join(lines), kb

    lines = [header]
    id_btns_1, id_btns_2 = [], []
    for idx, r in enumerate(rows):
        ic = "✅" if r["decision"] == "ALLOWED" else ("🔵" if r["decision"] == "ASK" else "⛔")
        tgt = html.escape(str(r["target"] or "-")[:22])
        t_ir = _fmt_tehran(r["ts"])
        lines.append(f"{ic} /l_{r['id']} | <code>{t_ir[6:]}</code> | <b>{r['actor']}</b> [{r['perm']}] → <code>{tgt}</code>")
        btn = {"text": f"🔎 #{r['id']}", "callback_data": f"uac:logdet:{r['id']}:{page}"}
        (id_btns_1 if idx < 4 else id_btns_2).append(btn)

    lines.append("\n<i>برای دیدن جزئیات کامل هر رکورد روی دستور آبی <code>/l_...</code> بزنید:</i>")

    nav = []
    if page > 1:
        nav.append({"text": "⏮️ ۱", "callback_data": "uac:logs:1"})
        nav.append({"text": "◀️", "callback_data": f"uac:logs:{page-1}"})
    nav.append({"text": f"📄 {page}/{total_pages}", "callback_data": "uac:logask:jump"})
    if page < total_pages:
        nav.append({"text": "▶️", "callback_data": f"uac:logs:{page+1}"})
        nav.append({"text": f"⏭️ {total_pages}", "callback_data": f"uac:logs:{total_pages}"})

    kb_rows = []
    # IDs callable via /l_<id> directly
    kb_rows.append(nav)
    kb_rows.extend([
        [{"text": "📥 دریافت فایل کامل", "callback_data": "uac:logexport"}],
        [{"text": ("✅ " if dec=="ALL" else "") + f"همه ({all_cnt})", "callback_data": "uac:logs:1:ALL"},
         {"text": ("✅ " if dec=="ALLOWED" else "") + f"ALLOWED ({dec_counts.get('ALLOWED',0)})", "callback_data": "uac:logs:1:ALLOWED"},
         {"text": ("✅ " if dec=="DENIED" else "") + f"DENIED ({dec_counts.get('DENIED',0)})", "callback_data": "uac:logs:1:DENIED"}],
        [{"text": ("✅ " if dec=="ASK" else "") + f"ASK ({dec_counts.get('ASK',0)})", "callback_data": "uac:logs:1:ASK"},
         {"text": ("✅ " if dec=="JIT_GRANTED" else "") + f"JIT ({dec_counts.get('JIT_GRANTED',0)})", "callback_data": "uac:logs:1:JIT_GRANTED"},
         {"text": "🏠 خانه", "callback_data": "uac:menu:home"}],
    ])
    return "\n".join(lines), {"inline_keyboard": kb_rows}

def render_log_detail(log_id: int, back_page: int = 1):
    conn = get_db()
    r = conn.execute("SELECT * FROM gate_logs WHERE id=?", (log_id,)).fetchone()
    conn.close()
    if not r:
        return "❌ رکورد مورد نظر پیدا نشد (ممکن است حذف شده باشد).", {"inline_keyboard": [[{"text": "⬅️ بازگشت به لیست", "callback_data": f"uac:logs:{back_page}"}]]}

    t_ir = _fmt_tehran(r["ts"])
    tk = _agent_team(r["actor"])
    txt = (
        f"🔎 <b>[جزئیات کامل لاگ #{r['id']}]</b>\n\n"
        f"🕒 <b>زمان تهران:</b> <code>{t_ir}</code>\n"
        f"🌐 <b>زمان UTC:</b> <code>{r['ts']}</code>\n"
        f"🤖 <b>ایجنت:</b> <code>{r['actor']}</code> | 📡 <b>کانال:</b> <code>{r['channel']}</code>\n"
        f"🔑 <b>نوع دسترسی:</b> <code>{r['perm']}</code>\n"
        f"🎯 <b>هدف / دستور کامل:</b>\n<code>{html.escape(str(r['target']))}</code>\n\n"
        f"⚖️ <b>نتیجه:</b> <b>{r['decision']}</b>\n"
        f"📝 <b>دلیل / شناسه درخواست:</b> <code>{html.escape(str(r['reason']))}</code>"
    )
    kb = {"inline_keyboard": [
        [{"text": f"🔧 تنظیم مجوزهای {r['actor'].upper()}", "callback_data": f"uac:ag:{r['actor']}:{tk}"}],
        [{"text": f"⬅️ بازگشت به صفحه {back_page}", "callback_data": f"uac:logs:{back_page}"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}],
    ]}
    return txt, kb

def delete_log_page_range(p_start: int, p_end: int) -> str:
    if p_start > p_end:
        p_start, p_end = p_end, p_start
    p_start = max(1, p_start)
    conn = get_db()
    offset = (p_start - 1) * PER_PAGE
    limit = (p_end - p_start + 1) * PER_PAGE
    rows = conn.execute(
        "SELECT id, ts, actor, channel, perm, target, decision, reason FROM gate_logs ORDER BY id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    if not rows:
        conn.close()
        return f"⚠️ در بازه صفحات {p_start} تا {p_end} رکوردی وجود نداشت."

    OFFLOAD_DIR.mkdir(parents=True, exist_ok=True)
    ts_tag = datetime.now(TEHRAN_TZ).strftime("%Y%m%d_%H%M%S")
    bkp_file = OFFLOAD_DIR / f"uac_logs_p{p_start}-{p_end}_{ts_tag}.json"
    bkp_data = [dict(r) for r in rows]
    bkp_file.write_text(json.dumps(bkp_data, ensure_ascii=False, indent=2), encoding="utf-8")

    ids = [r["id"] for r in rows]
    conn.executemany("DELETE FROM gate_logs WHERE id=?", [(i,) for i in ids])
    conn.commit()
    conn.close()
    return f"🗑️ <b>{len(ids)}</b> رکورد (صفحات <b>{p_start}</b> تا <b>{p_end}</b>) پاک شد و بکاپ آن در صف بایگانی <code>SWP</code> ذخیره شد."

def export_logs_html() -> tuple[Path, int]:
    conn = get_db()
    rows = conn.execute("SELECT id, ts, actor, channel, perm, target, decision, reason FROM gate_logs ORDER BY id DESC").fetchall()
    conn.close()

    OFFLOAD_DIR.mkdir(parents=True, exist_ok=True)
    ts_tag = datetime.now(TEHRAN_TZ).strftime("%Y%m%d_%H%M%S")
    out_file = OFFLOAD_DIR / f"uac_audit_logs_{ts_tag}.html"

    trs = []
    for r in rows:
        cls = "ok" if r["decision"] == "ALLOWED" else ("ask" if r["decision"] == "ASK" else "deny")
        trs.append(
            f"<tr class='{cls}'><td>#{r['id']}</td><td>{_fmt_tehran(r['ts'])}</td>"
            f"<td>{html.escape(str(r['channel']))}</td><td><b>{html.escape(str(r['actor']))}</b></td>"
            f"<td>{html.escape(str(r['perm']))}</td><td><code>{html.escape(str(r['target']))}</code></td>"
            f"<td>{html.escape(str(r['decision']))}</td><td>{html.escape(str(r['reason']))}</td></tr>"
        )

    doc = f"""<!DOCTYPE html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><title>گزارش جامع مجوزهای UAC</title>
<style>body{{font-family:Tahoma,sans-serif;background:#0f172a;color:#e2e8f0;padding:20px}}
table{{width:100%;border-collapse:collapse;margin-top:15px;font-size:13px}}
th,td{{border:1px solid #334155;padding:8px;text-align:right}}th{{background:#1e293b}}
tr.ok td:nth-child(7){{color:#4ade80;font-weight:bold}}tr.deny td:nth-child(7){{color:#f87171;font-weight:bold}}tr.ask td:nth-child(7){{color:#60a5fa;font-weight:bold}}
input{{padding:8px;width:300px;background:#1e293b;color:#fff;border:1px solid #475569;border-radius:6px}}</style></head>
<body><h2>🛡️ گزارش جامع مجوزهای UAC ({len(rows)} رکورد)</h2>
<input id="q" onkeyup="f()" placeholder="جستجو در ایجنت، ابزار یا نتیجه...">
<table id="t"><thead><tr><th>شناسه</th><th>زمان تهران</th><th>کانال</th><th>ایجنت</th><th>دسترسی</th><th>هدف / دستور</th><th>نتیجه</th><th>توضیح</th></tr></thead>
<tbody>{''.join(trs)}</tbody></table>
<script>function f(){{let v=document.getElementById('q').value.toLowerCase();for(let r of document.querySelectorAll('#t tbody tr'))r.style.display=r.innerText.toLowerCase().includes(v)?'':'none';}}</script>
</body></html>"""
    out_file.write_text(doc, encoding="utf-8")
    return out_file, len(rows)
