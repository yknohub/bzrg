#!/usr/bin/env python3
"""CCIL SWP Engine v2 - Native rsync/rclone/curl/git orchestrator (7-Gate compliant)."""
import argparse
import base64
import fnmatch
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

SWP_DIR = Path("/srv/bzrg/teams/atsh/swp")
CFG_FILE = SWP_DIR / "swp_config.json"
STATE_FILE = SWP_DIR / "swp_state.json"
LEDGER_FILE = SWP_DIR / "offload_ledger.json"
LOG_FILE = SWP_DIR / "logs" / "swp_events.jsonl"
UAC_GATE_URL = "http://127.0.77.1:7010/api/v1/gate"
UAC_NOTIFY_URL = "http://127.0.77.1:7010/uac/notify"
UAC_ENV = Path("/srv/bzrg/teams/atsh/uac/.env")
TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
RLM = "\u200f"

sys.path.insert(0, "/srv/bzrg/teams/atsh/swp")
try:
    from vault import vault_manager
except Exception:
    vault_manager = None


def log_event(level: str, event: str, detail: dict = None):
    rec = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "level": level.upper(),
        "component": "swp_engine",
        "event": event,
        "detail": detail or {},
    }
    line = json.dumps(rec, ensure_ascii=False)
    print(line, flush=True)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as e:
        print(json.dumps({"level": "ERROR", "event": "log_write_failed", "error": str(e)}), flush=True)


def atomic_write_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    raw = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    with tmp.open("w", encoding="utf-8") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def sanitize_secret(text: str, secret: str = "") -> str:
    out = re.sub(r"https://[^@\s]+@", "https://***@", text or "")
    if secret and len(secret) >= 6:
        out = out.replace(secret, "***")
    return out


def validate_allowed_path(path: Path, allowed_roots: list) -> bool:
    rp = os.path.realpath(str(path))
    for root in allowed_roots:
        rr = os.path.realpath(root)
        if rp == rr or rp.startswith(rr + os.sep):
            return True
    return False


def check_uac_gate(route: str, timeout: int = 8) -> dict:
    payload = json.dumps({"agent": "swp", "route": route}).encode("utf-8")
    req = urllib.request.Request(
        UAC_GATE_URL, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        log_event("WARNING", "uac_gate_unreachable", {"route": route, "error": str(e)})
        return {"allowed": False, "reason": f"uac_unreachable: {e}"}


def send_uac_alert(title: str, detail: str, kind: str = "error"):
    payload = json.dumps({"agent": "swp", "target": "swp_engine", "title": title, "detail": detail, "kind": kind}).encode("utf-8")
    req = urllib.request.Request(
        UAC_NOTIFY_URL, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        urllib.request.urlopen(req, timeout=8).read()
    except Exception as e:
        log_event("WARNING", "uac_notify_failed", {"error": str(e)})


def stream_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def load_json_safe(path: Path, default: dict) -> dict:
    if not path.exists():
        return dict(default)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        log_event("ERROR", "json_load_corrupt", {"path": str(path), "error": str(e)})
        return dict(default)


def load_state() -> dict:
    return load_json_safe(STATE_FILE, {
        "dashboard_msg_id": None,
        "last_run": "not_run",
        "status": "ready",
        "repos": {},
        "sent_items": [],
        "pending_items": [],
        "errors": [],
    })


def save_state(st: dict):
    atomic_write_json(STATE_FILE, st)


def get_gdrive_token_in_memory(sa_json_str: str) -> str:
    """Signs JWT using an in-memory kernel pipe (/dev/fd) — never writes key to /tmp."""
    sa = json.loads(sa_json_str)
    now = int(time.time())
    header = base64.urlsafe_b64encode(json.dumps({"alg": "RS256", "typ": "JWT"}).encode()).rstrip(b"=")
    claim = base64.urlsafe_b64encode(json.dumps({
        "iss": sa["client_email"],
        "scope": "https://www.googleapis.com/auth/drive.file",
        "aud": "https://oauth2.googleapis.com/token",
        "iat": now,
        "exp": now + 3600,
    }).encode()).rstrip(b"=")
    unsigned = header + b"." + claim

    r_fd, w_fd = os.pipe()
    try:
        os.write(w_fd, sa["private_key"].encode("utf-8"))
        os.close(w_fd)
        w_fd = -1
        res = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", f"/dev/fd/{r_fd}"],
            input=unsigned,
            capture_output=True,
            pass_fds=(r_fd,),
            timeout=15,
            check=True,
        )
    finally:
        if w_fd != -1:
            os.close(w_fd)
        os.close(r_fd)

    jwt_tok = unsigned + b"." + base64.urlsafe_b64encode(res.stdout).rstrip(b"=")
    data = urllib.parse.urlencode({
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": jwt_tok.decode(),
    }).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data, method="POST")
    resp = json.loads(urllib.request.urlopen(req, timeout=15).read().decode())
    return resp["access_token"]


def _is_excluded(rel_path: str, excludes: list) -> bool:
    parts = Path(rel_path).parts
    for pat in excludes:
        for p in parts:
            if fnmatch.fnmatch(p, pat):
                return True
        if fnmatch.fnmatch(rel_path, pat):
            return True
    return False


def sync_repo(name: str, r_cfg: dict, cfg: dict, state: dict, dry_run: bool = False, dry_report: dict = None):
    if r_cfg.get("release_only"):
        return
    allowed_roots = cfg.get("allowed_roots", ["/srv/bzrg"])
    sec_excludes = cfg.get("security_excludes", [".env", "*.env", "*.pem", "*.key", "*.db", "*.log", "__pycache__", ".git"])
    repo_dir = Path(r_cfg["local_dir"])
    if not validate_allowed_path(repo_dir, allowed_roots):
        msg = f"local_dir outside allowed_roots: {repo_dir}"
        log_event("ERROR", "path_validation_failed", {"repo": name, "path": str(repo_dir)})
        state["errors"].insert(0, msg)
        return

    if not dry_run:
        repo_dir.mkdir(parents=True, exist_ok=True)

    for entry in r_cfg.get("sources", []):
        src = Path(entry["src"])
        dst = repo_dir / entry["dst"]
        if not validate_allowed_path(src, allowed_roots):
            log_event("ERROR", "source_outside_allowed_roots", {"repo": name, "src": str(src)})
            state["errors"].insert(0, f"Blocked source: {src}")
            continue
        if not src.exists():
            lvl = "WARNING" if entry.get("optional") else "ERROR"
            log_event(lvl, "missing_source", {"repo": name, "src": str(src)})
            if not entry.get("optional"):
                state["errors"].insert(0, f"Missing source: {src}")
            continue

        merged_excludes = list(dict.fromkeys(sec_excludes + entry.get("exclude", [])))
        if src.is_file():
            if _is_excluded(src.name, merged_excludes):
                if dry_report is not None:
                    dry_report["excluded"].append(str(src))
                continue
            if dry_run:
                dry_report["copy"].append(f"{src} -> {dst}")
                dry_report["bytes"] += src.stat().st_size
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(["rsync", "-a", str(src), str(dst)], check=True, timeout=60)
            continue

        # Directory sync via native rsync -a --delete
        if not dry_run:
            dst.mkdir(parents=True, exist_ok=True)
        cmd = ["rsync", "-a", "--delete"]
        if dry_run:
            cmd.append("-in")
        for ex in merged_excludes:
            cmd.extend(["--exclude", ex])
        cmd.extend([str(src).rstrip("/") + "/", str(dst).rstrip("/") + "/"])

        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            log_event("ERROR", "rsync_failed", {"repo": name, "src": str(src), "err": res.stderr[:300]})
            state["errors"].insert(0, f"rsync {name}: {res.stderr[:100]}")
            continue

        if dry_run:
            for line in res.stdout.splitlines():
                if line.startswith("*deleting "):
                    dry_report["delete"].append(f"{entry['dst']}/{line[10:].strip()}")
                elif line.startswith(">f"):
                    rel_f = line.split(None, 1)[1].strip() if " " in line else line
                    fp = src / rel_f
                    sz = fp.stat().st_size if fp.is_file() else 0
                    dry_report["copy"].append(f"{src}/{rel_f} -> {dst}/{rel_f} ({sz} B)")
                    dry_report["bytes"] += sz
            # Record security-filtered files
            for root, dirs, files in os.walk(src):
                for fn in files:
                    rel_p = os.path.relpath(os.path.join(root, fn), src)
                    if _is_excluded(rel_p, merged_excludes):
                        dry_report["excluded"].append(f"{src}/{rel_p}")

    if dry_run:
        return

    if not (repo_dir / ".git").exists():
        subprocess.run(["git", "init", "-b", r_cfg.get("branch", "main")], cwd=repo_dir, check=True, capture_output=True, timeout=30)
        subprocess.run(["git", "config", "user.name", "SWP Weaver"], cwd=repo_dir, check=True, timeout=15)
        subprocess.run(["git", "config", "user.email", "swp@ccil.local"], cwd=repo_dir, check=True, timeout=15)

    subprocess.run(["git", "add", "-A"], cwd=repo_dir, check=True, timeout=60)
    changed = bool(subprocess.run(["git", "status", "--porcelain"], cwd=repo_dir, capture_output=True, text=True, timeout=30).stdout.strip())
    if changed:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        subprocess.run(["git", "commit", "-m", f"swp({name}): snapshot {ts}"], cwd=repo_dir, check=True, capture_output=True, timeout=60)

    remote = r_cfg.get("remote_url", "").strip()
    if not remote:
        state["repos"][name] = "local_snapshot_ready"
        return

    gate = check_uac_gate(f"swp_github_{name}", timeout=cfg.get("limits", {}).get("uac_timeout_sec", 8))
    if not gate.get("allowed"):
        state["repos"][name] = f"blocked_by_uac: {gate.get('reason', 'denied')}"
        log_event("WARNING", "uac_blocked_push", {"repo": name, "gate": gate})
        return

    tok = vault_manager.get_secret(r_cfg.get("vault_token_key", "")) if vault_manager else ""
    if not tok:
        state["repos"][name] = "missing_vault_token"
        log_event("WARNING", "missing_vault_token", {"repo": name})
        return

    # Pass GitHub token via http.extraHeader in memory — never written to .git/config
    b64_auth = base64.b64encode(f"x-access-token:{tok}".encode()).decode()
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    br = r_cfg.get("branch", "main")
    subprocess.run(
        ["git", "-c", f"http.extraHeader=Authorization: Basic {b64_auth}", "pull", "--rebase", "-X", "ours", remote, br],
        cwd=repo_dir, env=env, capture_output=True, text=True, timeout=120,
    )
    git_cmd = [
        "git", "-c", f"http.extraHeader=Authorization: Basic {b64_auth}",
        "push", "-u", remote, br,
    ]
    push = subprocess.run(git_cmd, cwd=repo_dir, env=env, capture_output=True, text=True, timeout=120)
    if push.returncode == 0:
        state["repos"][name] = "synced_github"
        if changed:
            state["sent_items"].insert(0, f"GitHub/{name} ({datetime.now(timezone.utc).strftime('%H:%M')})")
        log_event("INFO", "github_push_ok", {"repo": name})
    else:
        err_clean = sanitize_secret(push.stderr.strip(), tok)
        state["repos"][name] = "github_push_error"
        state["errors"].insert(0, f"Git/{name}: {err_clean[:120]}")
        log_event("ERROR", "github_push_failed", {"repo": name, "err": err_clean[:300]})


def curl_stream_gdrive(file_path: Path, folder_id: str, token: str, timeout: int = 120) -> bool:
    """Streams file directly from disk to Google Drive resumable upload via curl (zero RAM load)."""
    meta = {"name": file_path.name}
    if folder_id:
        meta["parents"] = [folder_id]
    init_req = urllib.request.Request(
        "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable",
        data=json.dumps(meta).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"},
        method="POST",
    )
    with urllib.request.urlopen(init_req, timeout=20) as resp:
        upload_url = resp.headers.get("Location")
    if not upload_url:
        return False

    res = subprocess.run(
        ["curl", "-fsS", "--max-time", str(timeout), "-X", "PUT", "--upload-file", str(file_path), upload_url],
        capture_output=True, text=True, timeout=timeout + 10,
    )
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip()[:200])
    out = json.loads(res.stdout or "{}")
    return bool(out.get("id"))


def process_drives(cfg: dict, state: dict, dry_run: bool = False, dry_report: dict = None):
    d_cfg = cfg.get("drives", {})
    hot = d_cfg.get("hot_offload", {})
    now = time.time()
    min_age = hot.get("min_age_minutes", 30) * 60
    ledger = load_json_safe(LEDGER_FILE, {"files": {}})

    token = None
    folder_id = hot.get("folder_id", "").strip()
    if not dry_run and vault_manager and folder_id:
        sa_raw = vault_manager.get_secret(hot.get("vault_sa_key", ""))
        if sa_raw:
            gate = check_uac_gate("swp_gdrive_offload", timeout=cfg.get("limits", {}).get("uac_timeout_sec", 8))
            if gate.get("allowed"):
                try:
                    token = get_gdrive_token_in_memory(sa_raw)
                except Exception as e:
                    log_event("ERROR", "gdrive_auth_failed", {"err": str(e)})
                    state["errors"].insert(0, f"GDrive Auth: {str(e)[:100]}")

    pending = []
    for w_dir in hot.get("watch_dirs", []):
        p = Path(w_dir)
        if not p.exists():
            continue
        for f in p.rglob("*"):
            if not f.is_file() or f.name.startswith(".") or f.name.endswith(".meta.json"):
                continue
            if (now - f.stat().st_mtime) < min_age:
                pending.append(f"{f.name} (waiting_min_age)")
                continue
            f_size = f.stat().st_size
            if dry_run:
                dry_report["offload_candidates"].append(f"{f} ({f_size} B)")
                if hot.get("delete_after_upload", True):
                    dry_report["delete"].append(f"{f} (after verified upload)")
                dry_report["bytes"] += f_size
                continue

            f_hash = stream_sha256(f)
            if str(f) in ledger["files"] and ledger["files"][str(f)].get("sha256") == f_hash:
                if hot.get("delete_after_upload", True):
                    f.unlink()
                    log_event("INFO", "offload_dedup_cleanup", {"file": str(f)})
                continue
            if not token:
                pending.append(f"{f.name} (no_gdrive_token_or_folder_id)")
                continue
            try:
                if curl_stream_gdrive(f, folder_id, token):
                    ledger["files"][str(f)] = {
                        "sha256": f_hash,
                        "size": f_size,
                        "uploaded_at": datetime.now(timezone.utc).isoformat(),
                    }
                    atomic_write_json(LEDGER_FILE, ledger)
                    state["sent_items"].insert(0, f"GDrive/{f.name}")
                    log_event("INFO", "gdrive_offload_ok", {"file": str(f), "size": f_size})
                    if hot.get("delete_after_upload", True):
                        f.unlink()
            except Exception as e:
                log_event("ERROR", "gdrive_offload_failed", {"file": str(f), "err": str(e)})
                state["errors"].insert(0, f"Upload {f.name}: {str(e)[:100]}")
                pending.append(f"{f.name} (upload_error)")
    state["pending_items"] = pending[:15]


def render_card(view: str = "main", state: dict = None) -> tuple[str, dict]:
    st = state or load_state()
    header = f"{RLM}🕸️ <b>[SWP · انتقال و خزانه v2]</b>"
    kb = {
        "inline_keyboard": [
            [
                {"text": "📊 وضعیت کلی", "callback_data": "swp:view:main"},
                {"text": "▶️ اجرای الان", "callback_data": "swp:run_now"},
            ],
            [
                {"text": f"⚠️ خطاها ({len(st.get('errors', []))})", "callback_data": "swp:view:errors"},
                {"text": "🔐 خزانه (Vault)", "callback_data": "swp:view:vault"},
                {"text": "🗺️ مسیرها", "callback_data": "swp:view:routes"},
            ],
        ]
    }
    if view == "errors":
        errs = st.get("errors", [])[:8]
        body = "\n".join(f"• <code>{e}</code>" for e in errs) if errs else "✅ هیچ خطایی ثبت نشده است."
        return f"{header}\n\n<b>خطاهای اخیر:</b>\n{body}", kb
    if view == "vault":
        items = vault_manager.list_metadata() if vault_manager else []
        lines = [f"• 🔐 <code>{i['name']}</code> [{i['category']}]" for i in items]
        body = "\n".join(lines) if lines else "خزانه خالی است."
        return f"{header}\n\n<b>کلیدهای Vault:</b>\n{body}", kb
    if view == "routes":
        cfg = load_json_safe(CFG_FILE, {})
        lines = []
        for k, rc in cfg.get("repos", {}).items():
            lines.append(f"• <b>{k}:</b> {'✅ متصل' if rc.get('remote_url') else '⏳ بدون URL'}")
        for k, dc in cfg.get("drives", {}).items():
            lines.append(f"• <b>{k}:</b> {'✅ متصل' if dc.get('folder_id') else '⏳ بدون Folder ID'}")
        return f"{header}\n\n<b>وضعیت کانال‌های خروجی SWP:</b>\n" + ("\n".join(lines) or "-"), kb
    repos_txt = "\n".join(f"• <b>{k}:</b> {v}" for k, v in st.get("repos", {}).items()) or "• در انتظار اجرا"
    text = (
        f"{header}\n🕒 <b>آخرین اجرا:</b> <code>{st.get('last_run')}</code>\n\n"
        f"{repos_txt}\n\n⏳ <b>در صف:</b> <code>{len(st.get('pending_items', []))}</code> | ⚠️ <b>خطاها:</b> <code>{len(st.get('errors', []))}</code>"
    )
    return text, kb


def update_telegram_dashboard(view: str = "main", force_new: bool = False):
    if not UAC_ENV.exists():
        return
    env = dict(l.strip().split("=", 1) for l in UAC_ENV.read_text().splitlines() if "=" in l)
    bot_tok = env.get("UAC_BOT_TOKEN", "")
    chat_id = env.get("ADMIN_TELEGRAM_ID", "")
    if not bot_tok or not chat_id:
        return
    st = load_state()
    text, kb = render_card(view, st)
    msg_id = None if force_new else st.get("dashboard_msg_id")

    def call_tg(method, payload):
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{bot_tok}/{method}",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=12) as r:
            return json.loads(r.read().decode("utf-8"))

    if msg_id:
        try:
            call_tg("editMessageText", {"chat_id": chat_id, "message_id": msg_id, "text": text, "parse_mode": "HTML", "reply_markup": kb})
            return
        except Exception as e:
            log_event("WARNING", "tg_edit_failed", {"err": str(e)})
    res = call_tg("sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "reply_markup": kb})
    new_id = (res.get("result") or {}).get("message_id")
    if new_id:
        st["dashboard_msg_id"] = new_id
        save_state(st)


def run_cycle(notify_tg: bool = True, dry_run: bool = False):
    if not CFG_FILE.exists():
        log_event("CRITICAL", "missing_config", {"path": str(CFG_FILE)})
        return {"ok": False, "error": "missing_config"}
    try:
        cfg = json.loads(CFG_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        log_event("CRITICAL", "invalid_config_json", {"err": str(e)})
        send_uac_alert("SWP Config Error", f"Invalid JSON in swp_config.json: {e}")
        return {"ok": False, "error": str(e)}

    st = load_state()
    dry_report = {"dry_run": True, "copy": [], "delete": [], "excluded": [], "offload_candidates": [], "bytes": 0} if dry_run else None
    if not dry_run:
        st["status"] = "running"
        st["errors"] = []

    for r_name, r_cfg in cfg.get("repos", {}).items():
        try:
            sync_repo(r_name, r_cfg, cfg, st, dry_run=dry_run, dry_report=dry_report)
        except Exception as e:
            log_event("ERROR", "sync_repo_exception", {"repo": r_name, "err": str(e)})
            st["errors"].insert(0, f"{r_name}: {str(e)[:100]}")

    try:
        process_drives(cfg, st, dry_run=dry_run, dry_report=dry_report)
    except Exception as e:
        log_event("ERROR", "process_drives_exception", {"err": str(e)})
        st["errors"].insert(0, f"drives: {str(e)[:100]}")

    if dry_run:
        dry_report["estimated_mb"] = round(dry_report["bytes"] / (1024 * 1024), 3)
        dry_report["excluded"] = sorted(set(dry_report["excluded"]))
        print(json.dumps(dry_report, ensure_ascii=False, indent=2))
        return dry_report

    st["sent_items"] = st["sent_items"][:20]
    st["errors"] = st["errors"][:20]
    st["last_run"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    st["status"] = "ok" if not st["errors"] else "completed_with_errors"
    save_state(st)
    if st["errors"]:
        send_uac_alert("SWP Cycle Errors", "; ".join(st["errors"][:3]))
    if notify_tg:
        update_telegram_dashboard("main", force_new=False)
    return st


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CCIL SWP Engine v2")
    parser.add_argument("--dry-run", action="store_true", help="Simulate sync and offload without modifying files")
    parser.add_argument("--card", action="store_true", help="Send fresh Telegram dashboard card")
    args = parser.parse_args()
    if args.card:
        update_telegram_dashboard("main", force_new=True)
    else:
        run_cycle(notify_tg=not args.dry_run, dry_run=args.dry_run)
