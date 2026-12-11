#!/usr/bin/env python3
import json, sqlite3, zlib
from datetime import datetime, timezone
from pathlib import Path

RAW_DIR = Path("/srv/bzrg/pyvd/registry/raw-en")
OUT_DIR = Path("/srv/bzrg/pyvd/registry/compiled")
OUT_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = OUT_DIR / "council.db"

def compile_all():
    if DB_PATH.exists():
        DB_PATH.unlink()
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE registry_items (
            agent_id TEXT,
            team TEXT,
            section TEXT,
            item_id TEXT,
            access TEXT,
            risk TEXT,
            battery_cost REAL,
            endpoint TEXT,
            l2_doc TEXT
        )
    """)
    c.execute("CREATE INDEX idx_agent ON registry_items(agent_id)")

    for jf in sorted(RAW_DIR.glob("*.json")):
        doc = json.loads(jf.read_text(encoding="utf-8"))
        agent_id = doc.get("agent_id", jf.stem)
        team = doc.get("team", "general")

        for section in ("connections", "gateways", "catalog"):
            for item in doc.get(section, []):
                item_id = item.get("id") or item.get("domain") or "unknown"
                c.execute(
                    "INSERT INTO registry_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        agent_id,
                        team,
                        section,
                        item_id,
                        item.get("access", "uac_required"),
                        item.get("risk", "YELLOW"),
                        float(item.get("battery_cost", 1.0)),
                        item.get("endpoint", item.get("domain", "")),
                        item.get("l2", ""),
                    ),
                )

        packed = zlib.compress(json.dumps(doc, separators=(",", ":")).encode("utf-8"), level=9)
        (OUT_DIR / f"{agent_id}.bin").write_bytes(packed)

    conn.commit()
    conn.close()
    print(f"COMPILED OK (WITH BATTERY): {datetime.now(timezone.utc).isoformat()}")

if __name__ == "__main__":
    compile_all()
