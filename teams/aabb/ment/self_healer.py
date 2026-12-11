#!/usr/bin/env python3
import json, sqlite3, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/pyvd")
from shared.brain import run_conscious_agent
from uac.funcs.tg_card import log_notification
from uac.funcs.tg_client import ADMIN_ID, tg_call
from uac.funcs.r9_quota import get_r9_quota_summary

REPORT_DIR = Path("/srv/bzrg/teams/aabb/daily/ment_reports/self_heal")
COMPILED_UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac_compiled.db")
DEDUP_SECONDS = 21600  # 6 hours

def _recent_green_report_exists() -> bool:
    if not COMPILED_UAC_DB.exists():
        return False
    try:
        conn = sqlite3.connect(COMPILED_UAC_DB, timeout=5)
        row = conn.execute(
            "SELECT ts FROM notifications WHERE agent='self_healer' AND status='report' ORDER BY ts DESC LIMIT 1"
        ).fetchone()
        conn.close()
        if not row or not row[0]:
            return False
        dt = datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds() < DEDUP_SECONDS
    except Exception:
        return False

def collect_diagnostics() -> dict:
    svcs = ["codr0", "bzrg-uac", "bzrg-mcp-hub", "bzrg-maus-adapter", "openmausbot", "bzrg-muss-spokesperson", "9router"]
    err_logs = {}
    for s in svcs:
        r = subprocess.run(["journalctl", "-u", s, "-n", "35", "--no-pager"], capture_output=True, text=True)
        bad = [l for l in r.stdout.splitlines() if any(k in l.lower() for k in ("error", "traceback", "401", "503", "429", "failed", "exception"))]
        if bad:
            err_logs[s] = bad[-8:]
    r9 = get_r9_quota_summary()
    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "service_errors": err_logs,
        "r9_quota": r9,
    }

def wait_for_r9(timeout: int = 20):
    import socket, time
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.77.1", 7800), timeout=1):
                return True
        except Exception:
            time.sleep(1)
    return False

def run_autonomous_bug_hunt(send_tg: bool = True):
    wait_for_r9(20)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    diag = collect_diagnostics()
    has_issue = bool(diag["service_errors"] or diag["r9_quota"].get("rate_limited_accounts", 0) > 0)

    if not has_issue and _recent_green_report_exists():
        return json.dumps({"ok": True, "dedup_skipped": True, "status": "green"}, ensure_ascii=False)

    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    (REPORT_DIR / f"diag-{ts_tag}.json").write_text(json.dumps(diag, ensure_ascii=False, indent=2), encoding="utf-8")

    prompt = (
        "یک ممیزی خودکار روی لاگ‌های خطا و سهمیه‌های زیر انجام بده. "
        "اگر خطای واقعی (مثل 401، 503، 429، خطای کد یا کمبود سهمیه) می‌بینی، ریشه‌اش را دقیق و کوتاه بنویس و راه‌حل عملی بده؛ "
        "اگر همه‌چیز سالم است فقط در ۳ خط خلاصه وضعیت سلامت سرویس‌ها و سهمیه اکانت‌های 9Router را بنویس:\n\n"
        + json.dumps(diag, ensure_ascii=False)[:3200]
    )
    analysis = run_conscious_agent("Autonomous-Health-Monitor", ADMIN_ID or 274004907, prompt)
    (REPORT_DIR / f"analysis-{ts_tag}.md").write_text(analysis, encoding="utf-8")

    log_notification(
        "info_report",
        "self_healer",
        "پایش سلامت و سهمیه",
        analysis[:900],
        dav_insight="پایش دوره‌ای مستقل بدون نیاز به دخالت دستی",
        target="autonomous-audit",
        status="report",
    )
    if send_tg and has_issue:
        tg_call("sendMessage", {
            "chat_id": ADMIN_ID or 274004907,
            "text": f"🩺 <b>[پایش سلامت و سهمیه · Self-Healer]</b>\n\n{analysis[:3500]}",
            "parse_mode": "HTML",
        })
    return analysis

if __name__ == "__main__":
    print(run_autonomous_bug_hunt(send_tg=True))
