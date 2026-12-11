#!/usr/bin/env python3
import json, secrets, sys
from datetime import datetime, timezone
from pathlib import Path

BASE = Path("/srv/muse-team")
REQ_FILE = BASE / "bus/requests.jsonl"
DEC_FILE = BASE / "bus/decisions.jsonl"
PENDING_FILE = BASE / "core/uac/pending.json"
CRIT_FILE = BASE / "core/dav/critiques.jsonl"

def now():
    return datetime.now(timezone.utc).isoformat()

def submit(actor, dept, action, detail):
    req_id = secrets.token_hex(4)
    entry = {
        "req_id": req_id,
        "ts": now(),
        "actor": actor,
        "department": dept,
        "action": action,
        "detail": detail,
        "status": "held_by_uac"
    }
    with open(REQ_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    pending = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
    pending[req_id] = entry
    PENDING_FILE.write_text(json.dumps(pending, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "req_id": req_id, "status": "held_by_uac"}))

def critique(req_id, verdict, risk_level, notes):
    entry = {
        "req_id": req_id,
        "ts": now(),
        "verdict": verdict,
        "risk_level": risk_level,
        "notes": notes
    }
    with open(CRIT_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print(json.dumps({"ok": True, "logged_critique_for": req_id}))

def decide(req_id, decision, reason=""):
    pending = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
    item = pending.pop(req_id, {"req_id": req_id})
    PENDING_FILE.write_text(json.dumps(pending, ensure_ascii=False, indent=2), encoding="utf-8")
    rec = {"req_id": req_id, "ts": now(), "decision": decision, "reason": reason, "request": item}
    with open(DEC_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(json.dumps({"ok": True, "req_id": req_id, "decision": decision}))

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "submit" and len(sys.argv) >= 6:
        submit(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
    elif cmd == "critique" and len(sys.argv) >= 6:
        critique(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
    elif cmd == "decide" and len(sys.argv) >= 4:
        decide(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "")
    elif cmd == "pending":
        print(PENDING_FILE.read_text(encoding="utf-8"))
    else:
        print("Usage: bus.py [submit|critique|decide|pending]")
