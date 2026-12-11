import json, os, tempfile
from datetime import datetime, timezone
from pathlib import Path

MEM_FILE = Path("/srv/bzrg/teams/aabb/history/ltm_memory.json")

def load_mem():
    if MEM_FILE.exists():
        try: return json.loads(MEM_FILE.read_text(encoding="utf-8"))
        except Exception:
            MEM_FILE.replace(MEM_FILE.with_suffix(".corrupt.json"))
    return {"scout_mode": "code", "preferences": [], "feedback_log": []}

def save_mem(data):
    MEM_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(MEM_FILE.parent), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, MEM_FILE)

def set_scout_mode(mode: str):
    m = load_mem(); m["scout_mode"] = mode; save_mem(m)

def add_preference(note: str):
    m = load_mem()
    m["preferences"].append({"ts": datetime.now(timezone.utc).isoformat()[:16], "rule": note.strip()})
    m["preferences"] = m["preferences"][-25:]
    save_mem(m)
