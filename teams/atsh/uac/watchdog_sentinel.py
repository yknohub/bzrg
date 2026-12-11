import json, os, sqlite3, subprocess, urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = Path("/srv/bzrg")
UAC_DB = BASE / "teams/atsh/history/uac.db"

CORE_SERVICES = [
    "bzrg-uac", "bzrg-a2a-gateway", "bzrg-mcp-hub",
    "bzrg-maus-adapter", "bzrg-user-registry", "bzrg-queue-worker",
    "bzrg-codr-bot", "bzrg-blendr-bot", "bzrg-crawlr-bot", "bzrg-feynr-bot",
    "bzrg-muss-spokesperson", "bzrg-nuls-spokesperson", "codr0", "9router",
]

EXCLUDE_ONESHOT = {
    "bzrg-watchdog",
    "bzrg-self-healer", "bzrg-battery-audit", "bzrg-caps-scanner",
    "bzrg-daily-report", "bzrg-dav-oracle", "bzrg-memory-consolidation",
    "bzrg-ment", "bzrg-swp-runner", "bzrg-swp-weekly", "bzrg-swp", "bzrg-tiered-wakeup",
    "bzrg-swp-orphan-scan", "bzrg-swp-weekly-review", "bzrg-swp-janitor",
}

def _is_oneshot(svc: str) -> bool:
    base_svc = svc.replace(".service", "")
    if base_svc == "bzrg-watchdog" or base_svc in EXCLUDE_ONESHOT:
        return True
    try:
        t = subprocess.check_output(
            ["systemctl", "show", "-p", "Type", "--value", base_svc],
            text=True, timeout=3, stderr=subprocess.DEVNULL
        ).strip()
        return t == "oneshot"
    except Exception:
        # fail-closed: skip service if systemctl show errors or times out
        return True

def _discover_services() -> list[str]:
    svcs = [s for s in CORE_SERVICES if not _is_oneshot(s)]
    try:
        out = subprocess.check_output(["systemctl", "list-units", "--type=service", "--all", "--plain", "--no-legend", "bzrg-*"], text=True, timeout=5)
        for l in out.splitlines():
            if not l.strip():
                continue
            name = l.split()[0].replace(".service", "")
            if name == "bzrg-watchdog" or _is_oneshot(name) or any(x in name for x in ("memory-consolidation", "daily-report")):
                continue
            if name not in svcs:
                svcs.append(name)
    except Exception:
        pass
    return svcs

SERVICES = _discover_services()

def _get_tg_creds():
    token, chat_id = "", "274004907"
    env_p = BASE / "teams/atsh/uac/.env"
    if env_p.exists():
        for line in env_p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                if k.strip() == "UAC_BOT_TOKEN":
                    token = v.strip().strip('"').strip("'")
                elif k.strip() in ("ADMIN_TELEGRAM_ID", "ADMIN_CHAT_ID"):
                    chat_id = v.strip().strip('"').strip("'")
    return token, chat_id

def _send_tg_alert(text: str, notif_id: int):
    token, chat_id = _get_tg_creds()
    if not token:
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "reply_markup": {
            "inline_keyboard": [[
                {"text": f"🔍 باز کردن پرونده #{notif_id}", "callback_data": f"uac:ntf:open:{notif_id}"},
                {"text": "🛠 ارجاع به dbugr", "callback_data": f"uac:ntf:act:{notif_id}:dispatch"}
            ]]
        }
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=10)
    except Exception:
        pass

_COOLDOWN_P = BASE / "teams/atsh/logs/watchdog_cooldown.json"

def _should_alert(svc: str, ttl: int = 1800) -> bool:
    now = time.time() if "time" in globals() else __import__("time").time()
    try:
        data = json.loads(_COOLDOWN_P.read_text(encoding="utf-8")) if _COOLDOWN_P.exists() else {}
    except Exception:
        data = {}
    if now - float(data.get(svc, 0.0)) < ttl:
        return False
    data[svc] = now
    _COOLDOWN_P.parent.mkdir(parents=True, exist_ok=True)
    _COOLDOWN_P.write_text(json.dumps(data), encoding="utf-8")
    return True

def check_and_heal():
    global SERVICES
    SERVICES = _discover_services()
    import sys
    sys.path.insert(0, str(BASE / "teams/atsh/uac"))
    from funcs.notif_ledger import log_notification

    broken = []
    for svc in SERVICES:
        if _is_oneshot(svc):
            continue
        st = subprocess.run(["systemctl", "is-active", svc], capture_output=True, text=True).stdout.strip()
        if st != "active":
            __import__("time").sleep(2)
            st2 = subprocess.run(["systemctl", "is-active", svc], capture_output=True, text=True).stdout.strip()
            if st2 == "active":
                continue
            subprocess.run(["systemctl", "restart", svc], check=False)
            new_st = subprocess.run(["systemctl", "is-active", svc], capture_output=True, text=True).stdout.strip()
            tail_log = subprocess.run(
                ["journalctl", "-u", svc, "-n", "12", "--no-pager"],
                capture_output=True, text=True
            ).stdout.strip()[-600:]
            broken.append((svc, st, new_st, tail_log))

    try:
        from datetime import datetime, timezone
        from funcs.db import get_db
        _dconn = get_db()
        _now_dt = datetime.now(timezone.utc)
        _pend_rows = _dconn.execute("SELECT id, created_at FROM decisions WHERE status='pending'").fetchall()
        for _pr in _pend_rows:
            try:
                _cdt = datetime.fromisoformat(str(_pr["created_at"]).replace("Z", "+00:00"))
                if _cdt.tzinfo is None:
                    _cdt = _cdt.replace(tzinfo=timezone.utc)
                if (_now_dt - _cdt).total_seconds() >= 600:
                    _dconn.execute("UPDATE decisions SET status='expired', updated_at=? WHERE id=?", (_now_dt.isoformat(), _pr["id"]))
            except Exception:
                pass
        _dconn.commit()
        _dconn.close()
    except Exception:
        pass

    for svc, old_st, new_st, tail_log in broken:
        if not _should_alert(svc):
            continue
        title = f"خطا و توقف سرویس {svc} (وضعیت جدید: {new_st})"
        body = f"سرویس {svc} در وضعیت {old_st} شناسایی شد و پاسبان دستور راه‌اندازی مجدد صادر کرد.\n\nآخرین لاگ خطا:\n{tail_log}"
        nid = log_notification("watchdog-sentinel", title, body, urgency="urgent", dav_note="نیاز به بررسی ریشه کرش توسط dbugr در صورت تکرار")
        _send_tg_alert(
            f"🚨 <b>[هشدار مرکزی پاسبان · پرونده #{nid}]</b>\n"
            f"• <b>سرویس:</b> <code>{svc}</code> ({old_st} ➔ {new_st})\n"
            f"• <b>دستور مشاهده:</b> /ntf_{nid}\n"
            f"💬 <i>برای دستور دادن روی این پیام Reply کنید یا پرونده را باز کنید.</i>",
            nid
        )

    print(json.dumps({"checked": len(SERVICES), "incidents": len(broken)}, ensure_ascii=False))

if __name__ == "__main__":
    check_and_heal()
