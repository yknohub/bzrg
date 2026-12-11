import sys
from pathlib import Path
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_accounts import add_or_update_account

def execute(params: dict) -> dict:
    alias = str(params.get("alias", "gh_main")).strip()
    provider = str(params.get("provider", "github")).strip().lower()
    token = str(params.get("token") or params.get("secret_token") or "").strip()
    cfg = {}
    if provider == "github":
        cfg["username"] = str(params.get("username", "")).strip()
        cfg["default_repo"] = str(params.get("default_repo", "ccil-sync")).strip()
        cfg["branch"] = str(params.get("branch", "main")).strip() or "main"
    elif provider == "gdrive":
        cfg["folder_id"] = str(params.get("folder_id", "")).strip()
        cfg["auth_type"] = str(params.get("auth_type", "service_account")).strip()
    else:
        cfg["endpoint"] = str(params.get("endpoint", "")).strip()
    cid, mid = params.get("_tg_chat_id"), params.get("_tg_msg_id")
    if cid and mid and token:
        try:
            import urllib.request as _ur, json as _js
            btok = ""
            for _l in Path("/srv/bzrg/teams/atsh/uac-bot/.env").read_text(encoding="utf-8").splitlines():
                if _l.startswith("BOT_TOKEN="):
                    btok = _l.split("=", 1)[1].strip()
            if btok:
                _ur.urlopen(_ur.Request(f"https://api.telegram.org/bot{btok}/deleteMessage", data=_js.dumps({"chat_id": cid, "message_id": mid}).encode(), headers={"Content-Type": "application/json"}, method="POST"), timeout=3).read()
        except Exception:
            pass
    res = add_or_update_account(alias, provider, cfg, secret_token=token)
    res["_learned_tip"] = "با ثبت username و توکن دارای دسترسی repo، سیستم هر مخزن موردنیاز را به‌صورت خودکار و خصوصی می‌سازد."
    return res
