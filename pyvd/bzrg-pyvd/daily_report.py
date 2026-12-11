#!/usr/bin/env python3
import json, sqlite3, sys, urllib.request
sys.path.insert(0, '/srv/bzrg/teams/atsh/uac')
from datetime import datetime, timedelta, timezone
from pathlib import Path

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")


def generate_and_send() -> dict:
    now_teh = datetime.now(TEHRAN_TZ)
    midnight_teh = now_teh.replace(hour=0, minute=0, second=0, microsecond=0)
    start_utc_iso = midnight_teh.astimezone(timezone.utc).isoformat()

    by_brain = {}
    total_msgs = 0
    if UAC_DB.exists():
        conn = sqlite3.connect(UAC_DB, timeout=10)
        try:
            rows = conn.execute(
                "SELECT brain, COUNT(*), COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0) FROM token_usage WHERE ts >= ? GROUP BY brain",
                (start_utc_iso,)
            ).fetchall()
            for br, cnt, itok, otok in rows:
                by_brain[br] = {"msgs": cnt, "in": itok, "out": otok}
                total_msgs += cnt
        except Exception:
            pass
        finally:
            conn.close()

    ch, rep = "unknown", {"used_pct": "?", "fair_pct": "?"}
    try:
        from funcs import battery_tehran as bt
        ch = bt.get_active_channel()
        rep = bt.get_battery_report(ch)
    except Exception:
        pass

    summary = (
        f"📊 گزارش روزانه CCIL ({now_teh.strftime('%Y-%m-%d')})\n"
        f"• کانال فعال: {ch} (مصرف: {rep.get('used_pct')}% / عادلانه: {rep.get('fair_pct')}%)\n"
        f"• پیام‌های ثبت‌شده امروز: {total_msgs}\n"
        f"• تفکیک مغزها: {json.dumps(by_brain, ensure_ascii=False)}"
    )
    try:
        req = urllib.request.Request(
            "http://127.0.77.1:7010/uac/notify",
            data=json.dumps({"agent": "ccil-sync", "category": "info", "title": "گزارش شبانه ۱۲ شب CCIL", "detail": summary}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=4).read()
    except Exception:
        pass
    prune_res = {}
    try:
        sys.path.insert(0, "/srv/bzrg/pyvd/bzrg-pyvd")
        from a2a_bridge.gateway import prune_packets
        prune_res = prune_packets()
    except Exception:
        pass
    return {"ok": True, "channel": ch, "pruned": prune_res, "total_msgs": total_msgs, "by_brain": by_brain, "summary": summary}


if __name__ == "__main__":
    print(json.dumps(generate_and_send(), ensure_ascii=False, indent=2))
