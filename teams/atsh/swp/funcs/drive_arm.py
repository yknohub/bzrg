import json, shutil, sqlite3, subprocess, time
from datetime import datetime, timezone
from pathlib import Path

SWP_DB = "/srv/bzrg/teams/atsh/history/swp.db"
STORAGE_ROOT = Path("/srv/bzrg/storage")
REMOTES = ["gd-hrs1", "gd-hrs2", "gd-hrs3"]

def _healthy_remotes() -> list[str]:
    ok = []
    for r in REMOTES:
        res = subprocess.run(["rclone", "lsd", f"{r}:", "--max-depth", "1"], capture_output=True)
        if res.returncode == 0:
            ok.append(r)
    return ok

def _disk_used_pct() -> float:
    total, used, _ = shutil.disk_usage("/")
    return (used / total) * 100.0 if total else 0.0

def run_offload() -> tuple[int, int]:
    conn = sqlite3.connect(SWP_DB)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS transfer_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT, arm TEXT, item TEXT, ok INTEGER, note TEXT
        )
    """)
    row = conn.execute("SELECT config_json FROM routes WHERE route_id='hot_offload' AND kind='arm'").fetchone()
    cfg = json.loads(row[0]) if row else {}

    min_age = cfg.get("min_age_minutes", 30) * 60
    del_after = cfg.get("delete_after_upload", True)
    high_pressure = _disk_used_pct() >= 70.0
    now = time.time()

    watch_roots = [STORAGE_ROOT] + [Path(d) for d in cfg.get("watch_dirs", []) if Path(d) != STORAGE_ROOT]
    candidates = []
    seen = set()
    for root in watch_roots:
        if not root.exists():
            continue
        for f in root.rglob("*"):
            if not f.is_file() or f.name.startswith(".") or f.name.endswith(".meta.json"):
                continue
            rp = str(f.resolve())
            if rp in seen:
                continue
            seen.add(rp)
            age = now - f.stat().st_mtime
            size_mb = f.stat().st_size / (1024 * 1024)
            if age >= min_age or (high_pressure and size_mb >= 5.0):
                candidates.append(f)

    if not candidates:
        conn.close()
        return 0, 0

    healthy = _healthy_remotes()
    if not healthy:
        ts = datetime.now(timezone.utc).isoformat()
        conn.execute("INSERT INTO transfer_log (ts, arm, item, ok, note) VALUES (?, 'rclone:gdrive', ?, 0, 'No healthy remote')", (ts, f"{len(candidates)} files"))
        conn.commit()
        conn.close()
        return 0, len(candidates)

    sent = 0
    for idx, f in enumerate(candidates):
        remote = healthy[idx % len(healthy)]
        ts = datetime.now(timezone.utc).isoformat()
        try:
            rel = f.relative_to(STORAGE_ROOT) if str(f).startswith(str(STORAGE_ROOT)) else Path("misc") / f.name
        except ValueError:
            rel = Path("misc") / f.name
        dst = f"{remote}:ccil-offload/{rel.as_posix()}"
        res = subprocess.run(["rclone", "copyto", str(f), dst], capture_output=True, text=True, timeout=120)
        if res.returncode == 0:
            sent += 1
            conn.execute("INSERT INTO transfer_log (ts, arm, item, ok, note) VALUES (?, ?, ?, 1, ?)", (ts, f"rclone:{remote}", f.name, dst))
            try:
                conn.execute("UPDATE file_ledger SET status='offloaded', note=? WHERE file_path=?", (dst, str(f.resolve())))
            except sqlite3.OperationalError:
                pass
            if del_after:
                f.unlink()
        else:
            err = (res.stderr or "rclone error").strip().splitlines()[-1][:100]
            conn.execute("INSERT INTO transfer_log (ts, arm, item, ok, note) VALUES (?, ?, ?, 0, ?)", (ts, f"rclone:{remote}", f.name, err))

    conn.commit()
    conn.close()
    return sent, max(0, len(candidates) - sent)
