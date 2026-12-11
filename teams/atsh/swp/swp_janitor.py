import argparse, hashlib, json, os, re, shutil, sqlite3, subprocess, sys, tarfile, time, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/teams/atsh/swp")
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import get_swp_db, record_location_move
from swp_weekly_review import execute_group_destination

BACKUP_ROOT = Path("/srv/bzrg/backups")
QUARANTINE_DIR = Path("/srv/bzrg/teams/atsh/history/.quarantine")
LOGS_DIR = Path("/srv/bzrg/logs")
DIGESTS_DIR = Path("/srv/bzrg/teams/aabb/daily/digests")
UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")
RETENTION_FILE = Path("/srv/bzrg/teams/atsh/swp/swp_retention.json")

CRITICAL_GUARD_FILES = [
    "/srv/bzrg/teams/atsh/uac/watchdog_sentinel.py",
    "/etc/systemd/system/bzrg-watchdog.service",
    "/srv/bzrg/pyvd/bzrg-pyvd/a2a_bridge/gateway.py",
    "/srv/bzrg/teams/atsh/uac/user-registry/server.py",
]

def _load_retention() -> dict:
    defaults = {
        "notifications_db_days": 14,
        "jsonl_logs_keep_rotated": 1,
        "tmp_dumps_hours": 24,
        "digests_local_days": 30,
        "other_orphans_quarantine_days": 7,
    }
    if RETENTION_FILE.exists():
        try:
            defaults.update(json.loads(RETENTION_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass
    return defaults

def _should_send_alert(conn, alert_key: str, ttl_sec: int = 6 * 3600) -> bool:
    h = hashlib.sha1(alert_key.encode("utf-8")).hexdigest()[:16]
    kv_k = f"janitor_dedup:{h}"
    now_ts = int(time.time())
    row = conn.execute("SELECT v FROM runtime_kv WHERE k=?", (kv_k,)).fetchone()
    if row and row[0]:
        try:
            if (now_ts - int(row[0])) < ttl_sec:
                return False
        except Exception:
            pass
    conn.execute("INSERT INTO runtime_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (kv_k, str(now_ts)))
    conn.commit()
    return True

def _notify_uac(kind: str, title: str, detail: str, target: str = "swp:janitor", reply_markup: dict = None):
    payload = {"agent": "swp_janitor", "kind": kind, "target": target, "title": title, "detail": detail, "send_telegram": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        req = urllib.request.Request(
            "http://127.0.77.1:7010/uac/notify",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=4).read()
    except Exception:
        pass

def _is_first_run_confirmed(conn) -> bool:
    row = conn.execute("SELECT v FROM runtime_kv WHERE k='janitor_first_run_confirmed'").fetchone()
    return bool(row and row[0] == "1")

def run_janitor(apply_changes: bool = False) -> dict:
    conn = get_swp_db()
    confirmed = _is_first_run_confirmed(conn)
    dry_run = (not apply_changes) or (not confirmed)
    ret = _load_retention()
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    now = time.time()

    purge_report = {
        "notifications_db": {"count": 0, "cold_link": ""},
        "jsonl_logs": {"count": 0, "cold_link": ""},
        "tmp_dumps": {"count": 0, "cold_link": ""},
        "digests": {"count": 0, "cold_link": ""},
        "core_keepers": {"count": 0, "policy": "keep"},
        "other_orphans_quarantine": {"count": 0, "cold_link": ""},
    }
    report = {
        "ts": now_iso,
        "dry_run": dry_run,
        "first_run_confirmed": confirmed,
        "backup_rotation": [],
        "ttl_temp_24h": [],
        "quarantine_orphans_7d": [],
        "cleaned_temp_logs": [],
        "sanity_alerts": [],
        "drift_alerts": [],
        "disk_used_pct": 0.0,
        "disk_pct": 0.0,
        "auto_offload": None,
        "purge_report": purge_report,
    }

    # 1) Backup rotation (keep latest 3 round* dirs)
    if BACKUP_ROOT.exists():
        round_dirs = sorted([d for d in BACKUP_ROOT.iterdir() if d.is_dir() and d.name.startswith("round")], key=lambda d: d.stat().st_mtime, reverse=True)
        for d in round_dirs[3:]:
            item = {"dir": str(d), "action": "tar->cold_drive->unlink"}
            if not dry_run:
                tar_p = Path(f"/tmp/{d.name}.tar.gz")
                with tarfile.open(tar_p, "w:gz") as tf:
                    tf.add(d, arcname=d.name)
                dst = f"gd-hrs1:ccil-cold-backups/{tar_p.name}"
                rc = subprocess.run(["rclone", "copyto", str(tar_p), dst], capture_output=True, text=True, timeout=180)
                if rc.returncode == 0:
                    shutil.rmtree(d)
                    tar_p.unlink(missing_ok=True)
                    uconn = sqlite3.connect(UAC_DB)
                    uconn.execute(
                        "INSERT INTO swp_backup_ledger (ts, week_tag, bot_scope, repo_history, repo_knowledge, sql_shard, md_count, status) VALUES (?, ?, 'backup_rotation', ?, '-', '-', 0, 'archived')",
                        (now_iso, d.name, dst),
                    )
                    uconn.commit(); uconn.close()
                    item["archived"] = dst
            report["backup_rotation"].append(item)

    # 2) notifications_db > 14d -> cold digest + purge
    notif_days = int(ret.get("notifications_db_days", 14))
    cutoff_notif = (now_dt - timedelta(days=notif_days)).isoformat()
    if UAC_DB.exists():
        uconn = sqlite3.connect(UAC_DB)
        uconn.row_factory = sqlite3.Row
        old_notifs = [dict(r) for r in uconn.execute("SELECT * FROM uac_notifications_v2 WHERE ts < ?", (cutoff_notif,)).fetchall()]
        purge_report["notifications_db"]["count"] = len(old_notifs)
        if old_notifs and not dry_run:
            nd_p = Path(f"/tmp/notifs_digest_{now_dt.strftime('%Y%m%d')}.jsonl")
            nd_p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in old_notifs), encoding="utf-8")
            nd_dst = f"gd-hrs1:ccil-cold-notifs/{nd_p.name}"
            rc = subprocess.run(["rclone", "copyto", str(nd_p), nd_dst], capture_output=True, text=True, timeout=120)
            if rc.returncode == 0:
                uconn.execute("DELETE FROM uac_notifications_v2 WHERE ts < ?", (cutoff_notif,))
                uconn.commit()
                purge_report["notifications_db"]["cold_link"] = nd_dst
            nd_p.unlink(missing_ok=True)
        uconn.close()

    # 3) tmp_dumps / temp_24h TTL
    ttl_hours = int(ret.get("tmp_dumps_hours", 24))
    rows_ttl = conn.execute("SELECT file_id, path, created_at FROM file_cards WHERE policy='temp_24h' AND destination!='expired'").fetchall()
    for r in rows_ttl:
        try:
            cdt = datetime.fromisoformat(r["created_at"])
            if (now_dt - cdt).total_seconds() >= ttl_hours * 3600:
                report["ttl_temp_24h"].append(r["path"])
                purge_report["tmp_dumps"]["count"] += 1
                if not dry_run:
                    Path(r["path"]).unlink(missing_ok=True)
                    conn.execute("UPDATE file_cards SET destination='expired' WHERE file_id=?", (r["file_id"],))
                    record_location_move(r["file_id"], "deleted", actor="swp_janitor")
        except Exception:
            pass

    # 4) digests > 30d local -> cold archive
    dig_days = int(ret.get("digests_local_days", 30))
    if DIGESTS_DIR.exists():
        for f in DIGESTS_DIR.rglob("*.md"):
            if f.is_file() and (now - f.stat().st_mtime) >= dig_days * 86400:
                purge_report["digests"]["count"] += 1
                if not dry_run:
                    ddst = f"gd-hrs1:ccil-cold-digests/{f.parent.name}/{f.name}"
                    rc = subprocess.run(["rclone", "copyto", str(f), ddst], capture_output=True, text=True, timeout=120)
                    if rc.returncode == 0:
                        purge_report["digests"]["cold_link"] = ddst
                        record_location_move(str(f.resolve()), f"drive:{ddst}", actor="swp_janitor")
                        f.unlink(missing_ok=True)

    # 5) jsonl_logs: keep current + .1; purge older (.2..9, .gz)
    if LOGS_DIR.exists():
        for f in LOGS_DIR.rglob("*"):
            if not f.is_file():
                continue
            is_old_rot = f.name.endswith(".gz") or any(f.name.endswith(f".{i}") for i in range(2, 10))
            if is_old_rot:
                report["cleaned_temp_logs"].append(str(f))
                purge_report["jsonl_logs"]["count"] += 1
                if not dry_run:
                    f.unlink(missing_ok=True)

    # 6) other_orphans_quarantine > 7d without decision -> purge without cold + S notif
    q_days = int(ret.get("other_orphans_quarantine_days", 7))
    if QUARANTINE_DIR.exists():
        other_purged = 0
        for f in QUARANTINE_DIR.rglob("*"):
            if f.is_file() and (now - f.stat().st_mtime) >= q_days * 86400:
                rp = str(f.resolve())
                card = conn.execute("SELECT file_id, category, destination FROM file_cards WHERE path=? OR current_location LIKE ?", (rp, f"quarantine:%{f.name}")).fetchone()
                if not card or (card["category"] == "other" and card["destination"] == "pending"):
                    other_purged += 1
                    if not dry_run:
                        f.unlink(missing_ok=True)
                        if card:
                            record_location_move(card["file_id"], "deleted", actor="swp_janitor")
        purge_report["other_orphans_quarantine"]["count"] = other_purged
        if other_purged > 0 and not dry_run:
            _notify_uac("info", "پاکسازی یتیم‌های قرنطینه (category=other)", f"تعداد {other_purged} فایل بی‌تصمیم پس از {q_days} روز پاکسازی شد.")

    # 7) core_keepers count
    purge_report["core_keepers"]["count"] = conn.execute("SELECT COUNT(*) FROM file_cards WHERE policy='keep'").fetchone()[0]

    # 8) Sanity checks (6h dedup) & SHA256 drift
    try:
        jout = subprocess.check_output(["journalctl", "-u", "bzrg-*", "--since", "1 hour ago", "--no-pager", "-o", "short"], text=True, timeout=8)
        counts = {}
        for line in jout.splitlines():
            if "Starting ccil-" in line:
                for tok in line.split():
                    if tok.startswith("bzrg-") and tok.endswith(".service"):
                        counts[tok] = counts.get(tok, 0) + 1
        for unit, cnt in counts.items():
            if cnt > 20:
                msg = f"یونیت {unit} در ۱ ساعت گذشته {cnt} بار استارت شده است!"
                report["sanity_alerts"].append(msg)
                if not dry_run and _should_send_alert(conn, f"loop_unit:{unit}"):
                    _notify_uac("error", f"هشدار حلقه سرویس ({unit})", msg)
    except Exception:
        pass

    for pid_dir in Path("/proc").iterdir():
        if not pid_dir.name.isdigit() or int(pid_dir.name) == os.getpid():
            continue
        try:
            cmd = (pid_dir / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="ignore")
            if re.search(r"\bsystemctl\b[^\n]*\brestart\b[^\n]*\bccil-", cmd) and "python3 - <<" not in cmd:
                msg = f"پروسه PID={pid_dir.name} با دستور مشکوک: {cmd[:140]}"
                report["sanity_alerts"].append(msg)
                if not dry_run and _should_send_alert(conn, f"loop_proc:{cmd[:80]}"):
                    _notify_uac("error", f"پروسه حلقه restart (PID {pid_dir.name})", msg)
        except Exception:
            pass

    for cf in CRITICAL_GUARD_FILES:
        cp = Path(cf)
        if not cp.exists():
            continue
        live_sha = hashlib.sha256(cp.read_bytes()).hexdigest()
        row_fc = conn.execute("SELECT sha256 FROM file_cards WHERE path=? AND category='code'", (str(cp.resolve()),)).fetchone()
        if row_fc and row_fc["sha256"] != live_sha:
            dmsg = f"تغییر ثبت‌نشده (SHA256 drift) در فایل حیاتی {cp.name}: stored={row_fc['sha256'][:12]} live={live_sha[:12]}"
            report["drift_alerts"].append(dmsg)
            if not dry_run and _should_send_alert(conn, f"sha_drift:{cp}:{live_sha[:12]}"):
                _notify_uac("error", f"تغییر بدون مجوز در {cp.name}", dmsg, target=str(cp))

    du = shutil.disk_usage("/")
    pct = round((du.used / du.total) * 100.0, 2) if du.total else 0.0
    report["disk_used_pct"] = pct
    report["disk_pct"] = pct
    if pct > 80.0:
        row_h = conn.execute("SELECT category, SUM(size_bytes) sb FROM file_cards WHERE destination='pending' GROUP BY category ORDER BY sb DESC LIMIT 1").fetchone()
        if row_h and not dry_run:
            report["auto_offload"] = execute_group_destination(row_h["category"], "drive", decided_by="janitor_df80")

    conn.commit()
    conn.close()

    if dry_run and not confirmed:
        _notify_uac(
            "approval",
            "تایید اولین اجرای جاروب‌گر SWP (Dry-Run)",
            f"دیسک: {pct}%\nnotifs>14d: {purge_report['notifications_db']['count']} | dumps>24h: {purge_report['tmp_dumps']['count']} | digests>30d: {purge_report['digests']['count']}",
            reply_markup={"inline_keyboard": [[{"text": "✅ تایید اجرای واقعی جاروب‌گر", "callback_data": "uac:swp:janitor_confirm"}]]},
        )
    return report

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    res = run_janitor(apply_changes=(args.apply and not args.dry_run))
    print(json.dumps(res, ensure_ascii=False, indent=2))
