import json, os, re, shutil, sqlite3, subprocess, sys, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path("/srv/bzrg")
TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
UAC_DB = BASE / "teams/atsh/history/uac.db"

def resolve_github_token(alias: str) -> str:
    sec_p = Path("/var/lib/bzrg/.vault/swp_secrets.json")
    if sec_p.exists():
        try:
            data = json.loads(sec_p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for container in [data.get("tokens", {}), data, data.get("secrets", {}), data.get("accounts", {})]:
                    if isinstance(container, dict) and alias in container:
                        val = container[alias]
                        if isinstance(val, str) and val.strip():
                            return val.strip()
                        if isinstance(val, dict):
                            for k in ("token", "secret", "pat", "access_token", "api_key"):
                                if val.get(k):
                                    return str(val[k]).strip()
        except Exception:
            pass
    return ""

def _resolve_pub_github() -> tuple[str, str]:
    try:
        if "/srv/bzrg/pyvd" not in sys.path:
            sys.path.insert(0, "/srv/bzrg/pyvd")
        from uac.funcs.vault_manager import get_pub_secret
        tok = (get_pub_secret("pub_github_token") or "").strip()
        if not tok:
            return "", ""
        req = urllib.request.Request(
            "https://api.github.com/user",
            headers={"Authorization": f"token {tok}", "Accept": "application/vnd.github.v3+json", "User-Agent": "CCIL-SWP"},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            login = json.loads(r.read().decode("utf-8")).get("login", "")
        return login, tok
    except Exception:
        return "", ""

def _send_single_s_notif(alias: str, repo_name: str):
    try:
        req = urllib.request.Request(
            "http://127.0.77.1:7010/uac/notify",
            data=json.dumps({
                "agent": "swp_lifecycle",
                "urgency": "S",
                "category": "system",
                "target": f"github:{alias}",
                "title": f"توکن گیت‌هاب {alias} در انتظار جایگزینی است",
                "detail": f"پوش به {alias}/{repo_name} رد شد (PENDING_ROTATION). از خزانه UAC → GitHub توکن را ثبت کنید.",
            }, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        pass

def ensure_repo_and_push(alias: str, repo_name: str, local_dir: Path, commit_msg: str) -> str:
    acc_p = BASE / "teams/atsh/swp/raw/accounts.json"
    accounts = json.loads(acc_p.read_text(encoding="utf-8")).get("accounts", {}) if acc_p.exists() else {}
    user = accounts.get(alias, {}).get("config", {}).get("username", "")
    token = resolve_github_token(alias)
    if (not user or not token) and alias == "gh_main":
        user, token = _resolve_pub_github()
    if token == "PENDING_ROTATION":
        _send_single_s_notif(alias, repo_name)
        return f"skipped_pending_rotation:{alias}"
    if not user or not token:
        return f"skipped_no_token:{alias}"

    req = urllib.request.Request(
        "https://api.github.com/user/repos",
        data=json.dumps({"name": repo_name, "private": True}).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github.v3+json",
            "Content-Type": "application/json",
        },
    )
    try:
        urllib.request.urlopen(req, timeout=15)
    except Exception:
        pass

    if not (local_dir / ".git").exists():
        subprocess.run(["git", "-C", str(local_dir), "init"], check=True)
        subprocess.run(["git", "-C", str(local_dir), "config", "user.email", "swp@mere-cat.local"], check=True)
        subprocess.run(["git", "-C", str(local_dir), "config", "user.name", "CCIL-SWP"], check=True)

    auth_url = f"https://{user}:{token}@github.com/{user}/{repo_name}.git"
    subprocess.run(["git", "-C", str(local_dir), "branch", "-M", "main"], check=False)
    subprocess.run(["git", "-C", str(local_dir), "remote", "remove", "origin"], stderr=subprocess.DEVNULL, check=False)
    subprocess.run(["git", "-C", str(local_dir), "remote", "add", "origin", auth_url], check=True)
    subprocess.run(["git", "-C", str(local_dir), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(local_dir), "commit", "-m", commit_msg], check=False)
    p = subprocess.run(["git", "-C", str(local_dir), "push", "-u", "origin", "main", "--force"], capture_output=True, text=True)
    return f"pushed:https://github.com/{user}/{repo_name}" if p.returncode == 0 else f"push_err:{p.stderr.strip()[:140]}"

def _sql_quote(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"

def hourly_disk_guard() -> dict:
    du = shutil.disk_usage("/")
    pct = round((du.used / du.total) * 100, 1)
    moved = []
    offload_dir = BASE / "sync/offload"
    offload_dir.mkdir(parents=True, exist_ok=True)
    for search_dir in (Path("/var/www/bzrg-exports"), BASE / "teams/atsh/uac/archives"):
        if not search_dir.exists():
            continue
        for f in search_dir.iterdir():
            if f.is_file() and f.stat().st_size > 5 * 1024 * 1024:
                shutil.move(str(f), str(offload_dir / f.name))
                moved.append(f.name)
    if moved or pct >= 80.0:
        subprocess.run(["rclone", "move", str(offload_dir), "gd-hrs1:ccil-offload", "--min-age", "1m"], check=False)
    return {"mode": "hourly_disk_guard", "disk_pct": pct, "offloaded_heavy_files": len(moved)}

def weekly_backup_cycle() -> dict:
    now = datetime.now(TEHRAN_TZ)
    year_str = now.strftime("%Y")
    week_tag = now.strftime("%Y-W%V")

    hist_repo_dir = BASE / f"sync/repo-history-{year_str}"
    md_dir = hist_repo_dir / "chats_markdown" / week_tag
    sql_dir = hist_repo_dir / "sql_weekly"
    md_dir.mkdir(parents=True, exist_ok=True)
    sql_dir.mkdir(parents=True, exist_ok=True)

    exported_chats = 0
    pruned_closed = 0
    sql_lines = [
        f"-- CCIL Sharded Weekly SQL Snapshot ({week_tag})",
        f"-- Restore command: sqlite3 /srv/bzrg/teams/atsh/history/uac.db < week_{week_tag}.sql",
        "BEGIN TRANSACTION;"
    ]

    if UAC_DB.exists():
        conn = sqlite3.connect(UAC_DB)
        # 1. استخراج نشست‌های چت به صورت Markdown + رکوردهای مستقل SQL هفتگی (INSERT OR IGNORE)
        try:
            rows = conn.execute(
                "SELECT bot_name, code, chat_id, title, status, parent_code, branch_summary, turns_count, created_at, updated_at, messages_json FROM chat_sessions_v3"
            ).fetchall()
            for r in rows:
                bot_name, code, chat_id, title, status, parent_code, b_sum, turns, c_at, u_at, m_json = r
                vals = ", ".join(_sql_quote(x) for x in r)
                sql_lines.append(
                    f"INSERT OR REPLACE INTO chat_sessions_v3 (bot_name, code, chat_id, title, status, parent_code, branch_summary, turns_count, created_at, updated_at, messages_json) VALUES ({vals});"
                )
                msgs = json.loads(m_json or "[]")
                md_lines = [
                    "---",
                    f"session_code: {code}",
                    f"week: {week_tag}",
                    f"bot: {bot_name}",
                    f"title: {title}",
                    f"turns: {turns}",
                    f"updated_at: {u_at}",
                    "---",
                    f"# [{code}] {title} ({week_tag})",
                    ""
                ]
                for m in msgs:
                    who = "👤 hamidr" if m.get("role") == "user" else f"🤖 {bot_name.upper()}"
                    md_lines.append(f"### {who}\n{m.get('content', '')}\n")
                (md_dir / f"{bot_name}_{code}.md").write_text("\n".join(md_lines), encoding="utf-8")
                exported_chats += 1
        except Exception:
            pass

        # 2. استخراج نوتیفیکیشن‌های همین هفته به فایل SQL هفتگی
        try:
            nrows = conn.execute(
                "SELECT id, ts, urgency, source, title, body_text, dav_note, status, operator_action, post_outcome, updated_at FROM uac_notifications_v2"
            ).fetchall()
            for nr in nrows:
                vals = ", ".join(_sql_quote(x) for x in nr)
                sql_lines.append(
                    f"INSERT OR IGNORE INTO uac_notifications_v2 (id, ts, urgency, source, title, body_text, dav_note, status, operator_action, post_outcome, updated_at) VALUES ({vals});"
                )
        except Exception:
            pass

        sql_lines.append("COMMIT;")
        (sql_dir / f"week_{week_tag}.sql").write_text("\n".join(sql_lines) + "\n", encoding="utf-8")

        # 3. سبک‌سازی دیتابیس سرور: حذف نشست‌های بسته (closed) قدیمی‌تر از ۱۴ روز پس از ثبت در بکاپ SQL هفتگی
        cutoff_iso = (now - timedelta(days=14)).isoformat()
        try:
            cur = conn.execute("DELETE FROM chat_sessions_v3 WHERE status='closed' AND updated_at < ?", (cutoff_iso,))
            pruned_closed = cur.rowcount
            conn.commit()
        except Exception:
            pass
        conn.close()

    # 4. بکاپ آخرین و بهینه‌ترین دانش ایجنت‌ها (gh-hrs2)
    know_repo_dir = BASE / f"sync/repo-knowledge-{year_str}"
    know_repo_dir.mkdir(parents=True, exist_ok=True)
    comp_dir = BASE / "pyvd/compiled_context"
    if comp_dir.exists():
        dst_comp = know_repo_dir / "compiled_context"
        if dst_comp.exists():
            shutil.rmtree(dst_comp)
        shutil.copytree(comp_dir, dst_comp)

    res_hist = ensure_repo_and_push("gh_hist", f"bzrg-history-{year_str}", hist_repo_dir, f"Weekly sharded history {week_tag}")
    res_know = ensure_repo_and_push("gh_know", f"bzrg-knowledge-{year_str}", know_repo_dir, f"Weekly optimized knowledge {week_tag}")

    # ثبت گزارش در جدول swp_backup_ledger برای نمایش در پنل SWP تلگرام
    try:
        c2 = sqlite3.connect(UAC_DB)
        c2.execute("""CREATE TABLE IF NOT EXISTS swp_backup_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, week_tag TEXT NOT NULL,
            bot_scope TEXT NOT NULL DEFAULT 'all', repo_history TEXT NOT NULL,
            repo_knowledge TEXT NOT NULL, sql_shard TEXT NOT NULL, md_count INTEGER DEFAULT 0, status TEXT NOT NULL)""")
        c2.execute(
            "INSERT INTO swp_backup_ledger (ts, week_tag, bot_scope, repo_history, repo_knowledge, sql_shard, md_count, status) VALUES (?, ?, 'all', ?, ?, ?, ?, 'ok')",
            (now.isoformat(), week_tag, res_hist.replace("pushed:", ""), res_know.replace("pushed:", ""), f"sql_weekly/week_{week_tag}.sql", exported_chats)
        )
        c2.commit()
        c2.close()
    except Exception:
        pass

    return {
        "mode": "weekly_backup",
        "week": week_tag,
        "exported_chats_md": exported_chats,
        "sql_shard": f"sql_weekly/week_{week_tag}.sql",
        "pruned_old_closed_sessions": pruned_closed,
        "history_push": res_hist,
        "knowledge_push": res_know
    }


    # Phase 11.5: weekly cold upload of state/digests & core_keepers snapshots
    try:
        import tarfile as _tf
        w_tar = Path(f"/tmp/bzrg_core_keepers_{datetime.now(timezone.utc).strftime('%Y%m%d')}.tar.gz")
        with _tf.open(w_tar, "w:gz") as tf:
            for kp in ["/srv/bzrg/teams/aabb/daily/digests", "/srv/bzrg/agents", "/srv/bzrg/teams/atsh/history/uac.db", "/srv/bzrg/teams/atsh/history/swp.db"]:
                if Path(kp).exists():
                    tf.add(kp, arcname=Path(kp).name)
        subprocess.run(["rclone", "copyto", str(w_tar), f"gd-hrs1:ccil-cold-weekly/{w_tar.name}"], capture_output=True, text=True, timeout=180)
        w_tar.unlink(missing_ok=True)
    except Exception:
        pass

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "hourly"
    out = weekly_backup_cycle() if mode == "weekly" else hourly_disk_guard()
    print(json.dumps(out, ensure_ascii=False))
