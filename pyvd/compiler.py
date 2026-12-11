#!/usr/bin/env python3
import json, sqlite3, zlib
from datetime import datetime, timezone
from pathlib import Path

BASE = Path("/srv/bzrg/pyvd")

def compile_uac():
    raw_dir = BASE / "uac/raw"
    out_dir = BASE / "uac/compiled"
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "uac.db"

    conn = sqlite3.connect(db_path)
    conn.execute("DROP TABLE IF EXISTS policies")
    conn.execute("""
        CREATE TABLE policies (
            target TEXT PRIMARY KEY,
            risk TEXT NOT NULL,
            action TEXT NOT NULL,
            battery_cost REAL NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS budgets (
            agent TEXT PRIMARY KEY,
            max_quota REAL NOT NULL,
            used_quota REAL NOT NULL DEFAULT 0.0,
            reset_date TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS decisions (
            id TEXT PRIMARY KEY,
            agent TEXT,
            target TEXT,
            risk TEXT,
            battery_cost REAL,
            title TEXT,
            detail TEXT,
            dav_note TEXT,
            status TEXT,
            created_at TEXT,
            updated_at TEXT
        )
    """)

    pol = json.loads((raw_dir / "policies.json").read_text(encoding="utf-8"))
    d = pol["default"]
    conn.execute("INSERT INTO policies VALUES ('default', ?, ?, ?)", (d["risk"], d["action"], float(d["battery_cost"])))
    for tgt, cfg in pol.get("rules", {}).items():
        conn.execute("INSERT INTO policies VALUES (?, ?, ?, ?)", (tgt, cfg["risk"], cfg["action"], float(cfg["battery_cost"])))

    bud = json.loads((raw_dir / "budgets.json").read_text(encoding="utf-8"))
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for ag, mx in bud.get("quotas", {}).items():
        conn.execute(
            "INSERT INTO budgets (agent, max_quota, used_quota, reset_date) VALUES (?, ?, 0.0, ?) "
            "ON CONFLICT(agent) DO UPDATE SET max_quota=excluded.max_quota",
            (ag, float(mx), today),
        )

    conn.execute("""
        CREATE TABLE IF NOT EXISTS routes (
            route_id TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            allowed_agents TEXT NOT NULL DEFAULT '*',
            fallback TEXT DEFAULT '',
            risk TEXT NOT NULL DEFAULT 'YELLOW',
            battery_cost REAL NOT NULL DEFAULT 2.0
        )
    """)
    routes_file = raw_dir / "routes.json"
    if routes_file.exists():
        rdata = json.loads(routes_file.read_text(encoding="utf-8")).get("routes", {})
        for rid, rcfg in rdata.items():
            conn.execute(
                "INSERT INTO routes (route_id, label, enabled, allowed_agents, fallback, risk, battery_cost) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(route_id) DO UPDATE SET label=excluded.label, allowed_agents=excluded.allowed_agents, "
                "fallback=excluded.fallback, risk=excluded.risk, battery_cost=excluded.battery_cost",
                (
                    rid,
                    rcfg.get("label", rid),
                    1 if rcfg.get("enabled", True) else 0,
                    rcfg.get("allowed_agents", "*"),
                    rcfg.get("fallback", ""),
                    rcfg.get("risk", "YELLOW").upper(),
                    float(rcfg.get("battery_cost", 2.0)),
                ),
            )

    conn.commit()
    conn.close()
    (out_dir / "uac_index.bin").write_bytes(zlib.compress(json.dumps({"pol": pol, "bud": bud}).encode("utf-8"), 9))

def compile_dav():
    raw_dir = BASE / "dav/raw"
    out_dir = BASE / "dav/compiled"
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "dav.db"

    conn = sqlite3.connect(db_path)
    conn.execute("DROP TABLE IF EXISTS profiles")
    conn.execute("""
        CREATE TABLE profiles (
            risk TEXT PRIMARY KEY,
            questions_json TEXT NOT NULL,
            mitigation TEXT NOT NULL
        )
    """)
    rules = json.loads((raw_dir / "rules.json").read_text(encoding="utf-8"))
    for risk, p in rules.get("profiles", {}).items():
        conn.execute("INSERT INTO profiles VALUES (?, ?, ?)", (risk.upper(), json.dumps(p["questions"]), p["mitigation"]))
    conn.commit()
    conn.close()

    oconn = sqlite3.connect(out_dir / "oracle.db")
    oconn.execute("""
        CREATE TABLE IF NOT EXISTS horizon_checks (
            check_id TEXT PRIMARY KEY,
            decision_id TEXT,
            agent TEXT,
            target TEXT,
            risk TEXT,
            horizon TEXT,
            due_at TEXT,
            status TEXT DEFAULT 'pending',
            verdict TEXT
        )
    """)
    oconn.commit()
    oconn.close()

def compile_swp():
    raw_dir = BASE / "swp/raw"
    out_dir = BASE / "swp/compiled"
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "swp.db"

    conn = sqlite3.connect(db_path)
    conn.execute("DROP TABLE IF EXISTS routes")
    conn.execute("""
        CREATE TABLE routes (
            route_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            config_json TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS runtime_kv (
            k TEXT PRIMARY KEY,
            v TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS transfer_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            arm TEXT NOT NULL,
            item TEXT NOT NULL,
            ok INTEGER NOT NULL,
            note TEXT
        )
    """)

    repos = json.loads((raw_dir / "repos.json").read_text(encoding="utf-8"))
    for r_id, cfg in repos.items():
        conn.execute("INSERT INTO routes VALUES (?, 'repo', ?)", (r_id, json.dumps(cfg)))

    arms = json.loads((raw_dir / "arms.json").read_text(encoding="utf-8"))
    for a_id, cfg in arms.items():
        conn.execute("INSERT INTO routes VALUES (?, 'arm', ?)", (a_id, json.dumps(cfg)))

    conn.commit()
    conn.close()

if __name__ == "__main__":
    compile_uac()
    compile_dav()
    compile_swp()
    print(f"ALL MODULES COMPILED OK: {datetime.now(timezone.utc).isoformat()}")
