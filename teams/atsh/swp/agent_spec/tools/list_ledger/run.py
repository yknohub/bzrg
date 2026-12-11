import sys
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import list_ledger

def execute(params: dict) -> dict:
    limit = min(int(params.get("limit", 15)), 50)
    agent = str(params.get("agent", "")).strip()
    rows = list_ledger(limit=limit, agent=agent)
    total_kb = round(sum(r["size_bytes"] for r in rows) / 1024, 2)
    return {
        "count": len(rows),
        "total_kb": total_kb,
        "files": rows,
        "_learned_tip": "محاسبه مجموع حجم به کیلوبایت وضعیت مصرف دیسک ایجنت‌ها را در یک نگاه مشخص می‌کند."
    }
