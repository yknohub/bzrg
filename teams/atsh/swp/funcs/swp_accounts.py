import base64, json, os, shutil, subprocess, tempfile, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

ACCOUNTS_FILE = Path("/srv/bzrg/teams/atsh/swp/raw/accounts.json")
SECRETS_FILE = Path("/var/lib/bzrg/.vault/swp_secrets.json")

SUPPORTED_PROVIDERS = {
    "github": {"desc": "اکانت GitHub (ساخت خودکار مخزن و پوش فایل)", "required": ["username"]},
    "gdrive": {"desc": "پوشه Google Drive (API مستقیم)", "required": ["folder_id"]},
    "rclone": {"desc": "Google Drive دائمی متصل از طریق rclone", "required": ["remote"]},
    "custom_webhook": {"desc": "اندپوینت سفارشی HTTP/S3 برای سیستم‌های آینده", "required": ["endpoint"]},
}

def _load_json(p: Path, default: dict) -> dict:
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return default

def _save_secure(p: Path, data: dict, mode: int = 0o644):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, mode)
    tmp.replace(p)

def add_or_update_account(alias: str, provider: str, config: dict, secret_token: str = "") -> dict:
    provider = provider.strip().lower()
    if provider not in SUPPORTED_PROVIDERS:
        return {"ok": False, "error": f"سرویس ناشناخته: {provider}. گزینه‌ها: {list(SUPPORTED_PROVIDERS.keys())}"}
    accs = _load_json(ACCOUNTS_FILE, {"accounts": {}})
    accs["accounts"][alias] = {
        "alias": alias,
        "provider": provider,
        "config": config,
        "enabled": True,
        "has_secret": bool(secret_token) or accs["accounts"].get(alias, {}).get("has_secret", False),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    _save_secure(ACCOUNTS_FILE, accs, 0o644)

    if secret_token:
        secs = _load_json(SECRETS_FILE, {"tokens": {}})
        secs["tokens"][alias] = secret_token.strip()
        _save_secure(SECRETS_FILE, secs, 0o600)

    return {"ok": True, "account": accs["accounts"][alias]}

def list_accounts() -> list:
    accs = _load_json(ACCOUNTS_FILE, {"accounts": {}}).get("accounts", {})
    secs = _load_json(SECRETS_FILE, {"tokens": {}}).get("tokens", {})
    out = []
    for alias, info in accs.items():
        tok = secs.get(alias, "")
        ready = bool(tok) and not tok.startswith("REPLACE_WITH_")
        row = dict(info)
        row["token_ready"] = ready
        out.append(row)
    return out

def get_account_with_secret(alias: str) -> tuple[dict | None, str]:
    accs = _load_json(ACCOUNTS_FILE, {"accounts": {}}).get("accounts", {})
    secs = _load_json(SECRETS_FILE, {"tokens": {}}).get("tokens", {})
    return accs.get(alias), secs.get(alias, "")

def ensure_github_repo(username: str, repo_name: str, token: str, private: bool = True) -> dict:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "CCIL-SWP/2.0",
    }
    check_url = f"https://api.github.com/repos/{username}/{repo_name}"
    try:
        urllib.request.urlopen(urllib.request.Request(check_url, headers=headers), timeout=15)
        return {"ok": True, "created": False}
    except urllib.error.HTTPError as e:
        if e.code != 404:
            return {"ok": False, "error": f"خطا در بررسی مخزن: {e}"}
    except Exception as e:
        return {"ok": False, "error": f"خطای شبکه: {e}"}

    create_payload = json.dumps({
        "name": repo_name,
        "private": private,
        "auto_init": True,
        "description": "CCIL Automated Storage & Sync Repository"
    }).encode("utf-8")
    try:
        req_mk = urllib.request.Request(
            "https://api.github.com/user/repos",
            data=create_payload,
            headers={**headers, "Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req_mk, timeout=20)
        return {"ok": True, "created": True}
    except Exception as e:
        return {"ok": False, "error": f"خطا در ساخت خودکار مخزن '{repo_name}': {e}"}

def push_file_to_github(alias: str, local_file: str, remote_path: str = "", commit_msg: str = "", repo_name: str = "") -> dict:
    acc, token = get_account_with_secret(alias)
    if not acc or acc.get("provider") != "github":
        return {"ok": False, "error": f"اکانت گیت‌هاب '{alias}' یافت نشد."}
    if not token or token.startswith("REPLACE_WITH_"):
        return {"ok": False, "error": f"توکن گیت‌هاب برای '{alias}' هنوز تنظیم نشده است."}
    src = Path(local_file)
    if not src.exists() or not src.is_file():
        return {"ok": False, "error": f"فایل محلی یافت نشد: {local_file}"}

    username = acc["config"].get("username", "").strip()
    rname = (repo_name or acc["config"].get("default_repo") or "ccil-sync").strip()
    branch = acc["config"].get("branch", "main").strip() or "main"
    if not username:
        return {"ok": False, "error": "نام کاربری (username) گیت‌هاب در اکانت ثبت نشده است."}

    ensured = ensure_github_repo(username, rname, token, private=True)
    if not ensured.get("ok"):
        return ensured
    repo = f"{username}/{rname}"

    rpath = (remote_path or f"ccil-sync/{src.name}").lstrip("/")
    api_url = f"https://api.github.com/repos/{repo}/contents/{urllib.parse.quote(rpath)}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "CCIL-SWP/2.0",
    }

    # دریافت sha فایل قبلی در صورت وجود برای آپدیت بدون خطا
    sha = None
    try:
        req_get = urllib.request.Request(f"{api_url}?ref={branch}", headers=headers)
        old_data = json.loads(urllib.request.urlopen(req_get, timeout=15).read().decode("utf-8"))
        sha = old_data.get("sha")
    except Exception:
        pass

    b64_content = base64.b64encode(src.read_bytes()).decode("ascii")
    payload = {
        "message": commit_msg or f"swp sync: {src.name}",
        "content": b64_content,
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha

    try:
        req_put = urllib.request.Request(
            api_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
            method="PUT",
        )
        res = json.loads(urllib.request.urlopen(req_put, timeout=20).read().decode("utf-8"))
        html_url = (res.get("content") or {}).get("html_url", "")
        return {"ok": True, "alias": alias, "repo": repo, "remote_path": rpath, "url": html_url}
    except Exception as e:
        return {"ok": False, "error": f"خطا در ارسال به GitHub: {e}"}

def upload_file_to_gdrive(alias: str, local_file: str) -> dict:
    acc, token = get_account_with_secret(alias)
    if not acc or acc.get("provider") != "gdrive":
        return {"ok": False, "error": f"اکانت گوگل درایو '{alias}' یافت نشد."}
    if not token or token.startswith("REPLACE_WITH_"):
        return {"ok": False, "error": f"توکن/کلید گوگل درایو برای '{alias}' هنوز تنظیم نشده است."}
    src = Path(local_file)
    if not src.exists() or not src.is_file():
        return {"ok": False, "error": f"فایل محلی یافت نشد: {local_file}"}

    folder_id = acc["config"].get("folder_id", "").strip()
    meta = {"name": src.name}
    if folder_id:
        meta["parents"] = [folder_id]

    boundary = "CCIL_SWP_BOUNDARY_9912"
    body = (
        f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
        f"{json.dumps(meta)}\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8") + src.read_bytes() + f"\r\n--{boundary}--\r\n".encode("utf-8")

    try:
        req = urllib.request.Request(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
            data=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": f"multipart/related; boundary={boundary}",
            },
            method="POST",
        )
        res = json.loads(urllib.request.urlopen(req, timeout=25).read().decode("utf-8"))
        return {"ok": True, "alias": alias, "drive_file_id": res.get("id"), "name": res.get("name")}
    except Exception as e:
        return {"ok": False, "error": f"خطا در آپلود Google Drive: {e}"}


def upload_file_via_rclone(alias: str, local_file: str, remote_subpath: str = "") -> dict:
    acc, _ = get_account_with_secret(alias)
    if not acc or acc.get("provider") != "rclone":
        return {"ok": False, "error": f"اکانت rclone '{alias}' یافت نشد."}
    src = Path(local_file)
    if not src.exists() or not src.is_file():
        return {"ok": False, "error": f"فایل محلی یافت نشد: {local_file}"}
    remote = acc["config"].get("remote", alias).rstrip(":")
    dest_path = (remote_subpath or f"ccil-sync/{src.name}").lstrip("/")
    target = f"{remote}:{dest_path}"
    try:
        p = subprocess.run(["rclone", "copyto", str(src), target], capture_output=True, text=True, timeout=60)
        if p.returncode != 0:
            return {"ok": False, "error": p.stderr.strip() or "خطای rclone"}
        return {"ok": True, "alias": alias, "target": target}
    except Exception as e:
        return {"ok": False, "error": f"خطا در اجرای rclone: {e}"}
