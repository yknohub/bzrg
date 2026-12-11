import json, sqlite3
from pathlib import Path

R9_DB = Path("/root/.9router/db/data.sqlite")

def get_r9_quota_summary() -> dict:
    if not R9_DB.exists():
        return {"ok": False, "error": "9Router DB not found", "providers": [], "combos": 0}
    conn = sqlite3.connect(R9_DB)
    cur = conn.cursor()
    tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}

    providers = []
    if "providerConnections" in tables:
        cols = [c[1] for c in cur.execute("PRAGMA table_info(providerConnections)").fetchall()]
        rows = cur.execute("SELECT * FROM providerConnections").fetchall()
        for row in rows:
            rec = dict(zip(cols, row))
            providers.append({
                "id": rec.get("id", ""),
                "provider": rec.get("provider", rec.get("type", "unknown")),
                "name": rec.get("name", rec.get("email", "acc")),
                "isActive": bool(rec.get("isActive", 1)),
                "status": rec.get("status", "ok"),
                "rateLimitedUntil": rec.get("rateLimitedUntil") or rec.get("cooldownUntil") or None,
            })

    combos = []
    if "combos" in tables:
        for r in cur.execute("SELECT name, kind, models FROM combos").fetchall():
            combos.append({"name": r[0], "kind": r[1], "models": r[2]})

    usage_stats = {}
    for t in ("usageLogs", "requestLogs", "logs"):
        if t in tables:
            cols = [c[1] for c in cur.execute(f"PRAGMA table_info({t})").fetchall()]
            if "provider" in cols:
                for pr, cnt in cur.execute(f"SELECT provider, COUNT(*) FROM {t} GROUP BY provider").fetchall():
                    usage_stats[str(pr)] = int(cnt)
            break

    conn.close()
    active_p = [p for p in providers if p["isActive"]]
    limited_p = [p for p in active_p if p["rateLimitedUntil"]]
    return {
        "ok": True,
        "total_accounts": len(providers),
        "active_accounts": len(active_p),
        "rate_limited_accounts": len(limited_p),
        "combos_count": len(combos),
        "providers": providers,
        "usage_counts": usage_stats,
    }
