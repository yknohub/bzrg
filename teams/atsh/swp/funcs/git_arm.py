import json, shutil, sqlite3, subprocess
from datetime import datetime, timezone
from pathlib import Path
from .vault_io import get_secret

SWP_DB = "/srv/bzrg/teams/atsh/history/swp.db"

def _copy_clean(src: Path, dst: Path, pattern=None, exclude=None):
    exclude = set(exclude or [])
    if not src.exists():
        return
    if src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.name in exclude or item.name.startswith(".") or item.name == "__pycache__":
            continue
        if pattern and not item.match(pattern):
            continue
        t = dst / item.name
        _copy_clean(item, t, exclude=exclude) if item.is_dir() else shutil.copy2(item, t)

def run_repo(repo_id: str) -> tuple[bool, str]:
    conn = sqlite3.connect(SWP_DB)
    row = conn.execute("SELECT config_json FROM routes WHERE route_id=? AND kind='repo'", (repo_id,)).fetchone()
    if not row:
        conn.close()
        return False, "Repo config not found"
    cfg = json.loads(row[0])

    repo_dir = Path(cfg["local_dir"])
    repo_dir.mkdir(parents=True, exist_ok=True)
    for c in repo_dir.iterdir():
        if c.name != ".git":
            shutil.rmtree(c) if c.is_dir() else c.unlink()
    for e in cfg.get("sources", []):
        _copy_clean(Path(e["src"]), repo_dir / e["dst"], e.get("pattern"), e.get("exclude"))

    if not (repo_dir / ".git").exists():
        subprocess.run(["git", "init", "-b", cfg.get("branch", "main")], cwd=repo_dir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "SWP Weaver"], cwd=repo_dir, check=True)
        subprocess.run(["git", "config", "user.email", "swp@ccil.local"], cwd=repo_dir, check=True)

    subprocess.run(["git", "add", "-A"], cwd=repo_dir, check=True)
    changed = bool(subprocess.run(["git", "status", "--porcelain"], cwd=repo_dir, capture_output=True, text=True).stdout.strip())
    ts = datetime.now(timezone.utc).isoformat()
    if changed:
        subprocess.run(["git", "commit", "-m", f"swp({repo_id}): {ts}"], cwd=repo_dir, check=True, capture_output=True)

    remote = cfg.get("remote_url", "").strip()
    if not remote:
        msg = "اسنپ‌شات محلی آماده (بدون URL)"
        conn.execute("INSERT INTO transfer_log (ts, arm, item, ok, note) VALUES (?, ?, ?, 1, ?)", (ts, f"git:{repo_id}", "snapshot", msg))
        conn.commit()
        conn.close()
        return True, msg

    tok = get_secret(cfg.get("vault_token_key", ""))
    auth_url = remote.replace("https://", f"https://x-access-token:{tok}@", 1) if tok and remote.startswith("https://") else remote
    remotes = subprocess.run(["git", "remote"], cwd=repo_dir, capture_output=True, text=True).stdout.split()
    subprocess.run(["git", "remote", "add" if "origin" not in remotes else "set-url", "origin", auth_url], cwd=repo_dir, check=True)
    subprocess.run(["git", "pull", "--rebase", "origin", cfg.get("branch", "main")], cwd=repo_dir, capture_output=True, text=True)
    push = subprocess.run(["git", "push", "-u", "origin", cfg.get("branch", "main")], cwd=repo_dir, capture_output=True, text=True)
    if push.returncode != 0:
        push = subprocess.run(["git", "push", "-u", "origin", cfg.get("branch", "main"), "--force"], cwd=repo_dir, capture_output=True, text=True)
    ok = push.returncode == 0
    note = "سینک با GitHub" if ok else (push.stderr or "Push error").strip().splitlines()[-1][:100]
    conn.execute("INSERT INTO transfer_log (ts, arm, item, ok, note) VALUES (?, ?, ?, ?, ?)", (ts, f"git:{repo_id}", "push", 1 if ok else 0, note))
    conn.commit()
    conn.close()
    return ok, note
