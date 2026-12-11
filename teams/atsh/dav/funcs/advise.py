import json, sqlite3
from datetime import datetime, timezone

DB = "/srv/bzrg/teams/atsh/dav/compiled/dav.db"

def get_advice(risk: str, target: str, battery_ok: bool) -> dict:
    row = None
    try:
        conn = sqlite3.connect(DB, timeout=5)
        row = conn.execute("SELECT questions_json, mitigation FROM profiles WHERE risk=?", (risk.upper(),)).fetchone()
        conn.close()
    except Exception as e:
        print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(), "level": "WARNING", "component": "dav_advise", "error": str(e)}), flush=True)
    if not row:
        qs, mit = ["Confirm scope?"], "Proceed with audit log."
    else:
        try:
            qs = json.loads(row[0])
        except Exception:
            qs = ["Confirm scope?"]
        mit = row[1]
    if not battery_ok:
        mit = "Battery budget exceeded; defer task or downgrade model. " + mit
    return {"questions": qs, "mitigation": mit}
