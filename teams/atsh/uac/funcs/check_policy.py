import sqlite3

DB = "/srv/bzrg/teams/atsh/history/uac_compiled.db"

def get_policy(target: str) -> dict:
    conn = sqlite3.connect(DB)
    row = conn.execute("SELECT risk, action, battery_cost FROM policies WHERE target=?", (target,)).fetchone()
    if not row:
        row = conn.execute("SELECT risk, action, battery_cost FROM policies WHERE target='default'").fetchone()
    conn.close()
    return {"target": target, "risk": row[0], "action": row[1], "battery_cost": float(row[2])}
