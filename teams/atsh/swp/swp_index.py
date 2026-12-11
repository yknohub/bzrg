import json, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import get_swp_db

def generate_weekly_index() -> dict:
    conn = get_swp_db()
    rows = [dict(r) for r in conn.execute("SELECT file_id, path, category, topic_class, week_tag, current_location, dest_url, size_bytes FROM file_cards ORDER BY created_at DESC").fetchall()]
    conn.close()

    per_loc = {"tg": 0, "drive": 0, "github": 0, "pages": 0, "local": 0, "other": 0}
    for r in rows:
        loc = (r.get("current_location") or "local").lower()
        if loc.startswith("tg:"):
            per_loc["tg"] += 1
        elif loc.startswith("drive:"):
            per_loc["drive"] += 1
        elif loc.startswith("github:"):
            per_loc["github"] += 1
        elif loc.startswith("pages:"):
            per_loc["pages"] += 1
        elif loc == "local":
            per_loc["local"] += 1
        else:
            per_loc["other"] += 1

    idx_obj = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_cards": len(rows),
        "per_location_counts": per_loc,
        "items": rows[:200],
    }
    out_p = Path("/srv/bzrg/teams/atsh/history/INDEX.json")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(idx_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    # Upload to Drive root
    drive_ok = False
    try:
        rc = subprocess.run(["rclone", "copyto", str(out_p), "gd-hrs1:ccil-cold-weekly/INDEX.json"], capture_output=True, text=True, timeout=60)
        drive_ok = (rc.returncode == 0)
    except Exception:
        pass
    return {"ok": True, "path": str(out_p), "per_location_counts": per_loc, "drive_uploaded": drive_ok}

if __name__ == "__main__":
    print(json.dumps(generate_weekly_index(), ensure_ascii=False, indent=2))
