import sqlite3
from datetime import datetime, timezone

DB = "/srv/bzrg/teams/atsh/history/uac_compiled.db"

def check_and_reserve(agent: str, cost: float, commit: bool = False) -> dict:
    short_ag = agent.split("/")[-1]
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    conn = sqlite3.connect(DB)
    row = conn.execute("SELECT max_quota, used_quota, reset_date FROM budgets WHERE agent=?", (short_ag,)).fetchone()
    if not row:
        def_row = conn.execute("SELECT max_quota FROM budgets WHERE agent='default'").fetchone()
        mx = float(def_row[0]) if def_row else 40.0
        conn.execute("INSERT INTO budgets VALUES (?, ?, 0.0, ?)", (short_ag, mx, today))
        used, r_date = 0.0, today
    else:
        mx, used, r_date = float(row[0]), float(row[1]), row[2]
        if r_date != today:
            used = 0.0
            conn.execute("UPDATE budgets SET used_quota=0.0, reset_date=? WHERE agent=?", (today, short_ag))

    remaining = round(mx - used, 2)
    enough = remaining >= cost
    if commit and enough:
        used = round(used + cost, 2)
        remaining = round(mx - used, 2)
        conn.execute("UPDATE budgets SET used_quota=? WHERE agent=?", (used, short_ag))
    conn.commit()
    conn.close()
    return {"agent": short_ag, "max": mx, "used": used, "remaining": remaining, "enough": enough}
