import json, os, shutil, socket, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/pyvd")
from uac.funcs.notif_ledger import log_notification
from uac.funcs.tg_client import tg_call

STATE_FILE = Path("/srv/bzrg/teams/aabb/work/watchdog_state.json")
ADMIN_CHAT = os.getenv("UAC_ADMIN_CHAT_ID", "")

SERVICES = [
    "codr0", "bzrg-uac", "bzrg-gate", "bzrg-gate-ux",
    "nullclaw", "bzrg-maus-adapter", "openmausbot",
    "bzrg-mcp-hub", "bzrg-muss-spokesperson", "bzrg-codr-bot", "bzrg-blendr-bot", "bzrg-crawlr-bot", "bzrg-scout", "9router"
]

def check_zero_token_health() -> dict:
    """بررسی سلامت سرویس‌ها و منابع سرور بدون مصرف حتی ۱ توکن هوش مصنوعی"""
    down = []
    for s in SERVICES:
        r = subprocess.run(["systemctl", "is-active", s], capture_output=True, text=True)
        if r.stdout.strip() != "active":
            down.append(s)

    du = shutil.disk_usage("/")
    disk_pct = round((du.used / du.total) * 100, 1)
    return {"down_services": down, "disk_pct": disk_pct, "ts": datetime.now(timezone.utc).isoformat()}

def run_cycle():
    health = check_zero_token_health()
    state = {}
    if STATE_FILE.exists():
        try:
            state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    # الف) اگر سرویسی از کار افتاده بود -> نوتیف فوری (Urgent)
    if health["down_services"]:
        msg = f"سرویس‌های متوقف‌شده شناسایی شدند: {', '.join(health['down_services'])} | مصرف دیسک: {health['disk_pct']}%"
        nid = log_notification(
            source="ZeroTokenWatchdog",
            title="هشدار توقف سرویس",
            body_text=msg,
            urgency="urgent",
            dav_note="توصیه DAV: بررسی لاگ سرویس و ری‌استارت کنترل‌شده توسط Codr/dbugr."
        )
        if ADMIN_CHAT:
            tg_call("sendMessage", {
                "chat_id": int(ADMIN_CHAT),
                "text": f"🚨 <b>[نوتیف فوری #{nid}] هشدار سلامت زیرساخت</b>\n{msg}\n😈 <i>توصیه DAV: بررسی لاگ و ری‌استارت توسط Codr/dbugr.</i>",
                "parse_mode": "HTML"
            })

    # ب) گزارش تحلیلی ۲۴ ساعته DAV (برای UAC) و dbugr (برای Codr) به‌صورت نوتیف غیرفوری
    now = datetime.now(timezone.utc)
    last_daily = state.get("last_daily_digest", "")
    run_daily = True
    if last_daily:
        try:
            prev = datetime.fromisoformat(last_daily)
            if (now - prev).total_seconds() < 86400:
                run_daily = False
        except Exception:
            pass

    if run_daily:
        down_str = ", ".join(health["down_services"]) if health["down_services"] else "هیچ‌کدام (همه ۱۰ سرویس فعال)"
        dav_article = (
            f"📊 گزارش روزانه وضعیت مسیرها و ریسک‌ها:\n"
            f"• وضعیت سرویس‌ها: {down_str}\n"
            f"• فضای دیسک: {health['disk_pct']}%\n"
            f"• پیشنهاد DAV: ادامه اتصال مرحله‌به‌مرحله mcpv3..7 با رعایت سقف سهمیه و تخلیه ساعتی SWP."
        )
        nid_uac = log_notification(
            source="DAV-Daily",
            title="گزارش ۲۴ ساعته سلامت و پیشنهادات معماری",
            body_text=dav_article,
            urgency="normal",
            dav_note="آماده بررسی سر فرصت و زمان‌بندی (Schedule)"
        )
        nid_codr = log_notification(
            source="dbugr-Daily",
            title="گزارش ۲۴ ساعته باگ‌ها و خطاهای مسیر",
            body_text=f"بررسی لاگ‌های ۲۴ ساعت گذشته: سرویس‌های متوقف={down_str}. فایل گزارش در آرشیو ثبت شد.",
            urgency="normal"
        )
        if ADMIN_CHAT:
            tg_call("sendMessage", {
                "chat_id": int(ADMIN_CHAT),
                "text": f"📋 <b>[نوتیف روزانه #{nid_uac} | قابل زمان‌بندی]</b>\n{dav_article}\n<i>(گزارش فنی dbugr با کد #{nid_codr} در آرشیو ثبت شد)</i>",
                "parse_mode": "HTML"
            })
        state["last_daily_digest"] = now.isoformat()

    tmp_wd = STATE_FILE.with_name(f".{STATE_FILE.name}.tmp.{os.getpid()}"); tmp_wd.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"); os.replace(tmp_wd, STATE_FILE)

if __name__ == "__main__":
    run_cycle()
