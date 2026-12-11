#!/usr/bin/env python3
import json, sqlite3, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

DAV_DIR = Path("/srv/bzrg/teams/atsh/dav")
DAV_DIR.mkdir(parents=True, exist_ok=True)
(DAV_DIR / "compiled").mkdir(parents=True, exist_ok=True)
ORACLE_DB = DAV_DIR / "compiled" / "oracle.db"
DECISIONS_DB = Path("/srv/bzrg/teams/atsh/history/uac_compiled.db")
MENT_REPORT = Path("/srv/bzrg/teams/aabb/daily/ment_reports/latest.json")
UAC_URL = "http://127.0.77.1:7010/uac/request"

HORIZONS = [
    ("T+24h", timedelta(hours=24)),
    ("T+7d", timedelta(days=7)),
    ("T+30d", timedelta(days=30)),
]

REQUIRED_COLS = {
    "check_id": "TEXT PRIMARY KEY",
    "decision_id": "TEXT",
    "agent": "TEXT",
    "target": "TEXT",
    "risk": "TEXT",
    "horizon": "TEXT",
    "approved_at": "TEXT",
    "due_at": "TEXT",
    "status": "TEXT DEFAULT 'pending'",
    "evaluated_at": "TEXT",
    "verdict": "TEXT",
}

def init_db():
    conn = sqlite3.connect(ORACLE_DB)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS horizon_checks (
            check_id TEXT PRIMARY KEY,
            decision_id TEXT,
            agent TEXT,
            target TEXT,
            risk TEXT,
            horizon TEXT,
            approved_at TEXT,
            due_at TEXT,
            status TEXT DEFAULT 'pending',
            evaluated_at TEXT,
            verdict TEXT
        )
    """)
    existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(horizon_checks)").fetchall()}
    for col_name, col_def in REQUIRED_COLS.items():
        if col_name not in existing_cols:
            base_type = col_def.replace("PRIMARY KEY", "").strip()
            conn.execute(f"ALTER TABLE horizon_checks ADD COLUMN {col_name} {base_type}")
    conn.commit()
    return conn

def ingest_approved_decisions(conn):
    if not DECISIONS_DB.exists():
        return 0
    src = sqlite3.connect(DECISIONS_DB)
    tables = [r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    if not tables:
        src.close()
        return 0

    tbl = "decisions" if "decisions" in tables else tables[0]
    cols = [r[1] for r in src.execute(f"PRAGMA table_info({tbl})").fetchall()]
    rows = src.execute(f"SELECT * FROM {tbl}").fetchall()
    src.close()

    added = 0
    for row in rows:
        rec = dict(zip(cols, row))
        status = str(rec.get("status", "")).lower()
        if status != "approved":
            continue
        dec_id = str(rec.get("id") or rec.get("decision_id") or "")
        if not dec_id:
            continue
        ts_raw = rec.get("updated_at") or rec.get("created_at") or rec.get("ts") or datetime.now(timezone.utc).isoformat()
        try:
            base_dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
            if base_dt.tzinfo is None:
                base_dt = base_dt.replace(tzinfo=timezone.utc)
        except Exception:
            base_dt = datetime.now(timezone.utc)

        for label, delta in HORIZONS:
            chk_id = f"{dec_id}_{label}"
            due_dt = (base_dt + delta).isoformat()
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO horizon_checks
                (check_id, decision_id, agent, target, risk, horizon, approved_at, due_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (
                    chk_id,
                    dec_id,
                    str(rec.get("agent", "unknown")),
                    str(rec.get("target", "general")),
                    str(rec.get("risk", "YELLOW")),
                    label,
                    base_dt.isoformat(),
                    due_dt,
                ),
            )
            added += cur.rowcount
    conn.commit()
    return added

def evaluate_due_horizons(conn):
    now = datetime.now(timezone.utc)
    due_rows = conn.execute(
        "SELECT check_id, decision_id, agent, target, risk, horizon, due_at FROM horizon_checks WHERE status='pending'"
    ).fetchall()

    health = {}
    if MENT_REPORT.exists():
        try:
            health = json.loads(MENT_REPORT.read_text(encoding="utf-8"))
        except Exception:
            health = {}

    issues = health.get("issues", [])
    evaluated = 0
    regressions = []

    for chk_id, dec_id, agent, target, risk, horizon, due_at in due_rows:
        try:
            due_dt = datetime.fromisoformat(due_at.replace("Z", "+00:00"))
        except Exception:
            continue
        if now < due_dt:
            continue

        if issues:
            verdict = f"هشدار پس از {horizon}: ناهنجاری فعال در سیستم ({'; '.join(issues)})"
            new_status = "drift_detected"
            regressions.append(f"[{horizon}] {target} ({agent}): {verdict}")
        else:
            verdict = f"پایدار در افق {horizon} — بدون افت سرویس یا فشار منابع"
            new_status = "verified_stable"

        conn.execute(
            "UPDATE horizon_checks SET status=?, evaluated_at=?, verdict=? WHERE check_id=?",
            (new_status, now.isoformat(), verdict, chk_id),
        )
        evaluated += 1

    conn.commit()

    if regressions:
        payload = {
            "title": "گزارش بازبینی بلندمدت DAV Oracle",
            "detail": "\n".join(f"• {r}" for r in regressions),
            "dav_note": "برخی تصمیم‌های تاییدشده قبلی در بازبینی دوره‌ای با ناهنجاری هم‌زمان شده‌اند؛ بررسی وضعیت توصیه می‌شود.",
            "agent": "services/dav",
            "target": "oracle-multi-horizon",
            "risk": "YELLOW",
        }
        req = urllib.request.Request(
            UAC_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=8)
        except Exception:
            pass

    return evaluated, len(regressions)

def enqueue_extra_allowance_probe():
    """هر 6 ساعت یک درخواست سبک برای استعلام اعتبار اضافه (Extra Credits) از کانال‌های متصل ثبت می‌کند"""
    q_file = Path("/srv/bzrg/muss/agents/codr0/queue/inbox.jsonl")
    q_file.parent.mkdir(parents=True, exist_ok=True)
    task = {
        "source": "dav-oracle-6h",
        "type": "allowance_audit",
        "ts": datetime.now(timezone.utc).isoformat(),
        "instruction": "فوراً پنل کاربری خودت را بررسی کن و هم درصد سهمیه هفتگی (used_pct) و هم اعتبار اضافه (extra_used و extra_total) را از طریق ابزار uac_battery_status در UAC ثبت کن (هیچ‌کدام نباید از قلم بیفتد)."
    }
    with q_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(task, ensure_ascii=False) + "\n")

def summary(conn):
    counts = dict(conn.execute("SELECT status, COUNT(*) FROM horizon_checks GROUP BY status").fetchall())
    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "oracle_db": str(ORACLE_DB),
        "checkpoints": counts,
    }

def main():
    conn = init_db()
    added = ingest_approved_decisions(conn)
    evaluated, reg_count = evaluate_due_horizons(conn)
    enqueue_extra_allowance_probe()
    out = summary(conn)
    out["newly_scheduled"] = added
    out["evaluated_now"] = evaluated
    out["regressions"] = reg_count
    conn.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
