import json, urllib.request
from pathlib import Path

PROFILES_FILE = Path("/srv/bzrg/pyvd/bots_core/bot_profiles.json")

def load_bot_profiles() -> list:
    if PROFILES_FILE.exists():
        try:
            return json.loads(PROFILES_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []

def get_bot_profile(bot_name: str) -> dict:
    for p in load_bot_profiles():
        if p.get("bot") == bot_name:
            return p
    return {}

def read_bot_token(prof: dict) -> str:
    ep = Path(prof.get("env_path", ""))
    key = prof.get("env_key", "BOT_TOKEN")
    if ep.exists():
        for line in ep.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith(f"{key}="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""

def _tg_post(token: str, method: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        return json.loads(urllib.request.urlopen(req, timeout=12).read().decode("utf-8"))
    except Exception as e:
        return {"ok": False, "error": str(e)}

def sync_telegram_bot_profile(bot_name: str, token_override: str = "") -> dict:
    prof = get_bot_profile(bot_name)
    if not prof:
        return {"ok": False, "bot": bot_name, "error": "profile_not_found"}
    tok = (token_override or read_bot_token(prof)).strip()
    if not tok:
        return {"ok": False, "bot": bot_name, "error": "token_unset"}

    # 1. Wipe old/default commands across all scopes
    for sc in ({"type": "default"}, {"type": "all_private_chats"}, {"type": "all_group_chats"}):
        _tg_post(tok, "deleteMyCommands", {"scope": sc})

    # 2. Set canonical English commands, bio (short_description), and description
    r_cmd = _tg_post(tok, "setMyCommands", {"commands": prof.get("commands", []), "scope": {"type": "default"}})
    r_bio = _tg_post(tok, "setMyShortDescription", {"short_description": prof.get("bio", "")[:120]})
    r_dsc = _tg_post(tok, "setMyDescription", {"description": prof.get("description", "")[:512]})

    ok = bool(r_cmd.get("ok")) and bool(r_bio.get("ok")) and bool(r_dsc.get("ok"))
    return {
        "ok": ok,
        "bot": bot_name,
        "commands_ok": bool(r_cmd.get("ok")),
        "bio_ok": bool(r_bio.get("ok")),
        "desc_ok": bool(r_dsc.get("ok")),
        "commands_count": len(prof.get("commands", [])),
    }

def sync_all_7_bots() -> list:
    return [sync_telegram_bot_profile(p["bot"]) for p in load_bot_profiles()]
