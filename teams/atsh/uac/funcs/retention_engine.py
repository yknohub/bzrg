import importlib.util, json, shutil, sqlite3, subprocess, tarfile, time, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
RET_CFG_FILE = Path("/srv/bzrg/teams/atsh/history/retention_config.json")
UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")
UAC_COMP_DB = Path("/srv/bzrg/teams/atsh/history/uac_compiled.db")
SWP_DB = Path("/srv/bzrg/teams/atsh/history/swp.db")
SWP_DIGEST_DIR = Path("/srv/bzrg/teams/aabb/daily/digests/swp")
WEEKLY_DIGEST_DIR = Path("/srv/bzrg/teams/aabb/daily/digests/weekly")
ALL_BOTS = ["daily-bot", "uac-bot", "codr-bot", "feynr-bot", "crawlr-bot", "blendr-bot", "muss-spokesperson", "nuls-spokesperson"]

def load_retention_config() -> dict:
    cfg = {}
    if RET_CFG_FILE.exists():
        try:
            cfg = json.loads(RET_CFG_FILE.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    changed = False
    if "global" not in cfg:
        cfg["global"] = {"flush_day": "thu", "flush_time": "22:00"}
        changed = True
    if "bots" not in cfg:
        cfg["bots"] = {}
        changed = True
    for b in ALL_BOTS:
        if b not in cfg["bots"]:
            cfg["bots"][b] = {"cold": "weekly", "clean": "weekly", "max_days": 30}
            changed = True
    if changed or not RET_CFG_FILE.exists():
        RET_CFG_FILE.parent.mkdir(parents=True, exist_ok=True)
        RET_CFG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg

def cycle_retention(bot_name: str, field: str) -> dict:
    order = ["weekly", "biweekly", "monthly", "now"]
    cfg = load_retention_config()
    b = cfg["bots"].setdefault(bot_name, {"cold": "weekly", "clean": "weekly", "max_days": 30})
    cur = b.get(field, "weekly")
    nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "weekly"
    b[field] = nxt
    RET_CFG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"bot": bot_name, "field": field, "value": nxt}

def _swp_ledger():
    sp = importlib.util.spec_from_file_location("swp_ledger", "/srv/bzrg/teams/atsh/swp/funcs/swp_ledger.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m

def _rclone_move(src: Path, remote_dir: str) -> tuple[bool, str]:
    candidates = [remote_dir]
    if remote_dir.startswith("gd-hrs3:"):
        candidates.append(remote_dir.replace("gd-hrs3:", "gd-hrs1:", 1))
    last_err = ""
    for rdir in candidates:
        dst = f"{rdir.rstrip('/')}/{src.name}"
        rc = subprocess.run(["rclone", "copyto", str(src), dst], capture_output=True, text=True, timeout=120)
        if rc.returncode == 0:
            src.unlink(missing_ok=True)
            return True, dst
        last_err = (rc.stderr or "rclone_error")[-160:]
    return False, last_err

def run_session_flush(dry_run: bool = False) -> dict:
    conn = sqlite3.connect(UAC_DB, timeout=15.0)
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA journal_mode=WAL")
    cutoff = (datetime.now(TEHRAN_TZ) - timedelta(days=7)).isoformat()
    sess_rows = conn.execute(
        "SELECT bot_name, code, chat_id, title, messages_json, updated_at FROM chat_sessions_v3 WHERE status='closed' AND archived=0 AND updated_at < ?",
        (cutoff,),
    ).fetchall()
    msg_rows = conn.execute(
        "SELECT id, chat_id, message_id, ts, bot_name FROM tg_msg_log WHERE ts < ?",
        ((datetime.now(timezone.utc) - timedelta(days=7)).isoformat(),),
    ).fetchall()
    res = {"dry_run": dry_run, "sessions_to_archive": len(sess_rows), "tg_msgs_to_delete": len(msg_rows), "tar_path": "", "cold_dst": ""}
    if dry_run:
        conn.close()
        return res
    if sess_rows:
        tmp_dir = Path("/tmp/bzrg_cold_sessions")
        tmp_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(TEHRAN_TZ).strftime("%Y%m%d_%H%M%S")
        tar_p = tmp_dir / f"sessions_{stamp}.tar.gz"
        with tarfile.open(tar_p, "w:gz") as tf:
            for b, code, cid, title, mjson, upd in sess_rows:
                jf = tmp_dir / f"{b}_{cid}_{code}.json"
                mf = tmp_dir / f"{b}_{cid}_{code}.md"
                jf.write_text(mjson or "[]", encoding="utf-8")
                mf.write_text(f"# {title} ({b}:{code})\nupdated_at: {upd}\n", encoding="utf-8")
                tf.add(jf, arcname=jf.name)
                tf.add(mf, arcname=mf.name)
                jf.unlink(missing_ok=True); mf.unlink(missing_ok=True)
        ok_rc, dst = _rclone_move(tar_p, "gd-hrs3:ccil-cold-sessions")
        res["cold_dst"] = dst
        if ok_rc:
            for b, code, cid, _, _, _ in sess_rows:
                conn.execute("UPDATE chat_sessions_v3 SET archived=1 WHERE bot_name=? AND chat_id=? AND code=?", (b, cid, code))
    conn.commit()
    conn.close()
    return res

def run_retention(dry_run: bool = False) -> dict:
    cfg = load_retention_config()
    report = {"dry_run": dry_run, "bots": {}}
    conn = sqlite3.connect(UAC_DB, timeout=15.0)
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA journal_mode=WAL")
    export_dir = Path("/srv/bzrg/teams/atsh/history/exports")
    for b, bc in cfg.get("bots", {}).items():
        clean_mode = bc.get("clean", "weekly")
        cold_mode = bc.get("cold", "weekly")
        max_days = int(bc.get("max_days", 30))
        cutoff_days = 0 if clean_mode == "now" else (7 if clean_mode == "weekly" else (14 if clean_mode == "biweekly" else 30))
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=cutoff_days)).isoformat()
        tg_targets = conn.execute(
            "SELECT id, chat_id, message_id FROM tg_msg_log WHERE (bot_name=? OR bot_name='') AND ts < ?",
            (b.replace("-", ""), cutoff_iso),
        ).fetchall()
        cache_targets = [str(p) for p in export_dir.glob(f"{b.replace('-','')}*.html")] if export_dir.exists() else []
        report["bots"][b] = {
            "cold": cold_mode,
            "clean": clean_mode,
            "max_days": max_days,
            "clean_tg_msgs": len(tg_targets),
            "clean_cache_files": cache_targets,
            "db_untouched": True,
        }
        if not dry_run and clean_mode == "now":
            for cf in cache_targets:
                Path(cf).unlink(missing_ok=True)
    conn.close()
    return report

def generate_swp_daily_digest(day_str: str = "") -> dict:
    day = day_str or datetime.now(TEHRAN_TZ).strftime("%Y-%m-%d")
    SWP_DIGEST_DIR.mkdir(parents=True, exist_ok=True)
    dig_p = SWP_DIGEST_DIR / f"{day}.md"
    conn = sqlite3.connect(SWP_DB, timeout=15.0)
    conn.row_factory = sqlite3.Row
    since_iso = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    rows = conn.execute(
        "SELECT file_id, path, category, destination, decided_at, dest_msg_id, location_history FROM file_cards WHERE created_at >= ? OR decided_at >= ? ORDER BY created_at DESC LIMIT 100",
        (since_iso, since_iso),
    ).fetchall()
    conn.close()
    lines = [f"# گزارش روزانه سِپ ({day})", f"- اقدامات ۲۴ ساعت اخیر: {len(rows)}", ""]
    for r in rows[:40]:
        lines.append(f"- `{r['file_id']}` | `{Path(r['path']).name}` | دسته={r['category']} | مقصد={r['destination']} | msg={r['dest_msg_id'] or '-'}")
    dig_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        _swp_ledger().register_file("swp", str(dig_p), policy="keep", note=f"گزارش روزانه سِپ {day}", meta={"category": "digest"})
    except Exception:
        pass
    return {"ok": True, "digest_path": str(dig_p), "count": len(rows)}

def run_digest_cycle(today_str: str = "") -> dict:
    today = today_str or datetime.now(TEHRAN_TZ).strftime("%Y-%m-%d")
    gen = generate_swp_daily_digest(today)
    moved = []
    for p in sorted(SWP_DIGEST_DIR.glob("*.md")):
        if p.stem < today:
            ok, dst = _rclone_move(p, "gd-hrs3:ccil-cold-reports")
            moved.append({"file": p.name, "ok": ok, "dst": dst, "local_exists": p.exists()})
    return {"ok": True, "today": gen, "cold_moved_yesterday": moved}

def run_weekly_flush(dry_run: bool = False) -> dict:
    today_teh = datetime.now(TEHRAN_TZ)
    week_tag = f"{today_teh.isocalendar().year}-W{today_teh.isocalendar().week:02d}"
    WEEKLY_DIGEST_DIR.mkdir(parents=True, exist_ok=True)
    rep_p = WEEKLY_DIGEST_DIR / f"{week_tag}.md"

    # 1. Summary counts
    err_cnt = 0
    err_breakdown = {}
    log_sizes = {}
    for lp in Path("/srv/bzrg/logs").glob("*.jsonl"):
        log_sizes[lp.name] = lp.stat().st_size
        f_errs = [ln[:180] for ln in lp.read_text(encoding="utf-8", errors="ignore").splitlines()[-500:] if '"ERROR"' in ln]
        if f_errs:
            err_cnt += len(f_errs)
            err_breakdown[lp.name] = {"count": len(f_errs), "samples": f_errs[-3:]}

    uac_c = sqlite3.connect(UAC_COMP_DB, timeout=15.0)
    cut_7d = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    cut_14d = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat()
    gate_old = uac_c.execute("SELECT COUNT(*) FROM gate_logs WHERE ts < ?", (cut_7d,)).fetchone()[0]
    ntf_old = uac_c.execute("SELECT COUNT(*) FROM notifications WHERE ts < ?", (cut_14d,)).fetchone()[0]
    dec_tot = uac_c.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]

    target_files = []
    for lp in Path("/srv/bzrg/logs").glob("*.jsonl.*"):
        if not lp.name.endswith(".1"):
            target_files.append(str(lp))
    for cp in [Path("/srv/bzrg/teams/atsh/history/dailybot_wh_cache.json")]:
        if cp.exists():
            target_files.append(str(cp))
    for idx_tmp in Path("/tmp").glob("INDEX*.json"):
        target_files.append(str(idx_tmp))

    rep_md = [
        f"# خلاصه هفتگی سیستم ({week_tag})",
        f"- خطاهای لاگ: {err_cnt}",
        f"- تصمیم‌ها: {dec_tot}",
        f"- لاگ‌های گیت >۷ روز: {gate_old}",
        f"- نوتیف‌های >۱۴ روز: {ntf_old}",
        f"- فایل‌های هدف پاکسازی: {len(target_files)}",
    ]
    if not dry_run:
        rep_p.write_text("\n".join(rep_md) + "\n", encoding="utf-8")
        try:
            _swp_ledger().register_file("retention", str(rep_p), policy="keep", note=f"گزارش هفتگی {week_tag}", meta={"category": "digest"})
        except Exception:
            pass
        uac_c.execute("DELETE FROM gate_logs WHERE ts < ?", (cut_7d,))
        uac_c.execute("DELETE FROM notifications WHERE ts < ?", (cut_14d,))
        uac_c.commit()
        for tf in target_files:
            Path(tf).unlink(missing_ok=True)
        # Emit S notification
        try:
            req = urllib.request.Request(
                "http://127.0.77.1:7010/uac/notify",
                data=json.dumps({
                    "agent": "retention_engine",
                    "kind": "summary",
                    "target": week_tag,
                    "title": f"فلاش هفتگی {week_tag}",
                    "detail": f"gate_logs={gate_old}, notifications={ntf_old}, files={len(target_files)}",
                    "send_telegram": False,
                }, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=4).read()
        except Exception:
            pass
    uac_c.close()
    return {
        "dry_run": dry_run,
        "week_tag": week_tag,
        "error_count": err_cnt,
        "error_breakdown": err_breakdown,
        "flush_errors": [],
        "decisions": dec_tot,
        "gate_logs_gt7d": gate_old,
        "notifications_gt14d": ntf_old,
        "target_files": target_files,
        "log_sizes_bytes": log_sizes,
    }
