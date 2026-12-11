#!/usr/bin/env python3
import datetime, json, os, shutil, subprocess
from pathlib import Path

ROOT = Path(os.environ.get("CCIL_PREFIX", "/srv/bzrg"))
TEAMS = ["atsh", "aabb", "baad", "khak"]
DRIVE_BASE = "gd-hrs1:bzrg-daily-reports"

def run_team_cycle(team: str, dry_run: bool = False) -> dict:
    tdir = ROOT / "teams" / team
    logs_dir = tdir / "logs"
    daily_dir = tdir / "daily"
    work_dir = tdir / "work"
    for d in (logs_dir, daily_dir, work_dir):
        d.mkdir(parents=True, exist_ok=True)
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    log_files = [p for p in logs_dir.rglob("*") if p.is_file()]
    total_bytes = sum(p.stat().st_size for p in log_files)
    report_path = daily_dir / f"daily_{team}_{today}.md"
    lines = [
        f"# Daily Report — Team {team} ({today} UTC)",
        f"- Log files scanned: {len(log_files)}",
        f"- Total log bytes: {total_bytes}",
    ]
    for p in sorted(log_files)[:30]:
        lines.append(f"  - {p.relative_to(logs_dir)} ({p.stat().st_size} B)")
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    cold_ok = False
    if not dry_run:
        r = subprocess.run(
            ["rclone", "copyto", str(report_path), f"{DRIVE_BASE}/{team}/{report_path.name}"],
            capture_output=True, text=True, timeout=60
        )
        cold_ok = (r.returncode == 0)
        if cold_ok:
            for d in (daily_dir, logs_dir, work_dir):
                for item in d.iterdir():
                    if item.is_dir():
                        shutil.rmtree(item)
                    else:
                        item.unlink()
    return {"team": team, "logs_count": len(log_files), "bytes": total_bytes, "cold_archived": cold_ok, "purged": cold_ok}

if __name__ == "__main__":
    import sys
    dry = ("--dry-run" in sys.argv)
    out = [run_team_cycle(t, dry_run=dry) for t in TEAMS]
    print(json.dumps(out, ensure_ascii=False))
