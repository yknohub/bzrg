import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
STATS_FILE = Path("/srv/bzrg/teams/atsh/history/cycle_latency.json")

def get_current_cycle_info() -> dict:
    now = datetime.now(TEHRAN_TZ)
    # محاسبه سیکل ۳ ساعته از شروع هفته (شنبه 00:00 تهران) -> ۱ تا ۵۶
    days_since_sat = (now.weekday() - 5) % 7
    week_start = (now - timedelta(days=days_since_sat)).replace(hour=20, minute=2, second=0, microsecond=0)
    if now < week_start:
        week_start -= timedelta(days=7)
    elapsed_sec = max(0.0, (now - week_start).total_seconds())
    cycle_num = min(56, int(elapsed_sec // 10800) + 1)
    cycle_start = week_start + timedelta(hours=(cycle_num - 1) * 3)
    cycle_end = cycle_start + timedelta(hours=3)
    rem_min = max(1, int((cycle_end - now).total_seconds() // 60))

    avg_sec = 8
    if STATS_FILE.exists():
        try:
            d = json.loads(STATS_FILE.read_text(encoding="utf-8"))
            avg_sec = max(3, int(d.get("avg_sec", 8)))
        except Exception:
            pass
    eta_time = (now + timedelta(seconds=avg_sec)).strftime("%H:%M:%S")
    return {
        "cycle": cycle_num,
        "now_str": now.strftime("%H:%M:%S"),
        "window": f"{cycle_start.strftime('%H:%M')}–{cycle_end.strftime('%H:%M')}",
        "rem_min": rem_min,
        "avg_sec": avg_sec,
        "eta_str": eta_time,
    }

def record_response_latency(sec: float):
    STATS_FILE.parent.mkdir(parents=True, exist_ok=True)
    old = 8.0
    if STATS_FILE.exists():
        try:
            old = float(json.loads(STATS_FILE.read_text(encoding="utf-8")).get("avg_sec", 8.0))
        except Exception:
            pass
    new_avg = round((old * 0.7) + (max(1.0, sec) * 0.3), 1)
    STATS_FILE.write_text(json.dumps({"avg_sec": new_avg}), encoding="utf-8")
