import json, sqlite3
from datetime import datetime, timezone
from .git_arm import run_repo
from .drive_arm import run_offload
from .vault_io import list_keys

SWP_DB = "/srv/bzrg/teams/atsh/history/swp.db"
RLM = "\u200f"

def _kb():
    return {
        "inline_keyboard": [
            [
                {"text": "📊 وضعیت کلی", "callback_data": "swp:view:main"},
                {"text": "▶️ اجرای الان", "callback_data": "swp:run:all"},
            ],
            [
                {"text": "⚠️ خطاها", "callback_data": "swp:view:errors"},
                {"text": "🔐 خزانه (Vault)", "callback_data": "swp:view:vault"},
                {"text": "🗺️ مسیرها", "callback_data": "swp:view:routes"},
            ],
        ]
    }

def execute_sync() -> tuple[str, dict]:
    ok1, note1 = run_repo("infra")
    ok2, note2 = run_repo("assets")
    sent, pend = run_offload()
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    conn = sqlite3.connect(SWP_DB)
    conn.execute("INSERT OR REPLACE INTO runtime_kv VALUES ('last_run', ?)", (ts,))
    conn.execute("INSERT OR REPLACE INTO runtime_kv VALUES ('repo_infra', ?)", (note1,))
    conn.execute("INSERT OR REPLACE INTO runtime_kv VALUES ('repo_assets', ?)", (note2,))
    conn.execute("INSERT OR REPLACE INTO runtime_kv VALUES ('offload_stat', ?)", (f"{sent} ارسال / {pend} صف",))
    conn.commit()
    conn.close()
    return render_view("main")

def render_view(view: str = "main") -> tuple[str, dict]:
    conn = sqlite3.connect(SWP_DB)
    header = f"{RLM}🕸️ <b>[SWP · انتقال و خزانه]</b>"
    if view == "errors":
        rows = conn.execute("SELECT ts, arm, item, note FROM transfer_log WHERE ok=0 ORDER BY id DESC LIMIT 6").fetchall()
        conn.close()
        body = "\n".join(f"• <code>{r[1]}</code> ({r[2]}): {r[3]}" for r in rows) if rows else "✅ هیچ خطایی ثبت نشده است."
        return f"{header}\n\n<b>خطاهای اخیر:</b>\n{body}", _kb()
    if view == "vault":
        conn.close()
        keys = list_keys()
        body = "\n".join(f"• 🔐 <code>{k[0]}</code> [{k[1]}]" for k in keys) if keys else "خزانه خالی است."
        return f"{header}\n\n<b>کلیدهای قفل‌شده (AES-256):</b>\n{body}", _kb()
    if view == "routes":
        rows = conn.execute("SELECT route_id, kind, config_json FROM routes").fetchall()
        conn.close()
        lines = []
        for r_id, kind, cfg_s in rows:
            cfg = json.loads(cfg_s)
            lbl = cfg.get("label", r_id)
            connected = bool(cfg.get("remote_url") or cfg.get("folder_id"))
            st = "✅ متصل" if connected else "⏳ منتظر تنظیم لینک/آیدی"
            lines.append(f"• <b>{lbl}:</b> {st}")
        body = "\n".join(lines) if lines else "مسیری تعریف نشده است."
        return f"{header}\n\n<b>وضعیت ۴ کانال خروجی:</b>\n{body}", _kb()

    kv = dict(conn.execute("SELECT k, v FROM runtime_kv").fetchall())
    recent = conn.execute("SELECT arm, item, note FROM transfer_log WHERE ok=1 ORDER BY id DESC LIMIT 3").fetchall()
    conn.close()
    rec_txt = "\n".join(f"• <code>{r[0]}</code>: {r[1]} ({r[2]})" for r in recent) or "• هنوز انتقالی انجام نشده"
    text = (
        f"{header}\n"
        f"{RLM}🕒 <b>آخرین اجرا:</b> <code>{kv.get('last_run', 'اجرا نشده')}</code>\n"
        f"{RLM}📦 <b>Infra:</b> {kv.get('repo_infra', '-')}\n"
        f"{RLM}🎨 <b>Assets:</b> {kv.get('repo_assets', '-')}\n"
        f"{RLM}☁️ <b>تخلیه ابری:</b> {kv.get('offload_stat', '0 ارسال / 0 صف')}\n\n"
        f"{RLM}<b>آخرین عملیات:</b>\n{rec_txt}"
    )
    return text, _kb()
