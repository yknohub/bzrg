import os, shutil
import json, secrets, subprocess, sys
from pathlib import Path

VAULT_FILE = Path("/srv/bzrg/teams/atsh/history/mcp_vault.json")
SWP_KEYS_FILE = Path("/srv/bzrg/teams/atsh/history/swp_active_keys.json")

def _mask_secret(tok: str) -> str:
    if not tok:
        return "تنظیم‌نشده"
    if len(tok) <= 10:
        return tok[:3] + "***"
    return f"{tok[:6]}...{tok[-4:]}"

def list_swp_vault_accounts() -> list:
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("swp_accounts", "/srv/bzrg/teams/atsh/swp/funcs/swp_accounts.py")
        _sa = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_sa)
        list_accounts, get_account_with_secret = _sa.list_accounts, _sa.get_account_with_secret
        out = []
        for acc in list_accounts():
            alias = acc["alias"]
            _, sec = get_account_with_secret(alias)
            acc["masked_secret"] = _mask_secret(sec or "")
            out.append(acc)
        return out
    except Exception:
        return []

def rotate_swp_account_token(alias: str, new_token: str) -> str:
    new_token = new_token.strip()
    if not new_token:
        return "⚠️ توکن خالی است."
    if "/srv/bzrg/teams/atsh/swp" not in sys.path:
        sys.path.insert(0, "/srv/bzrg/teams/atsh/swp")
    from funcs.swp_accounts import get_account_with_secret
    from vault import vault_manager as swp_vm

    info, _ = get_account_with_secret(alias)
    if not info:
        return f"⚠️ اکانت <code>{alias}</code> در SWP یافت نشد."
    swp_vm.set_secret(f"swp_{alias}", new_token)
    from funcs.swp_accounts import add_or_update_account
    add_or_update_account(alias, info.get("provider", "github"), info.get("config", {}), secret_token=new_token)
    return f"✅ توکن جدید اکانت <b>{alias}</b> (<code>{_mask_secret(new_token)}</code>) با امنیت کامل در خزانه SWP ثبت شد."

def _load_vault() -> dict:
    if not VAULT_FILE.exists():
        return {"channels": {}, "bots": {}}
    try:
        return json.loads(VAULT_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        corrupt_bak = VAULT_FILE.with_name(f"vault.json.corrupt.{int(__import__('time').time())}")
        try:
            shutil.copy2(VAULT_FILE, corrupt_bak)
        except Exception:
            pass
        raise RuntimeError(f"VAULT_CORRUPT_FAIL_CLOSED: {e} (backup: {corrupt_bak})")

def _save_vault(data: dict):
    VAULT_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = VAULT_FILE.with_name(f".vault.json.tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, VAULT_FILE)

def create_next_channel() -> str:
    data = _load_vault()
    nums = [int(k[4:]) for k in data["channels"] if k.startswith("mcpv") and k[4:].isdigit()]
    nxt = max(nums, default=0) + 1
    ch = f"mcpv{nxt}"
    data["channels"][ch] = {
        "version": f"v{nxt}",
        "token": secrets.token_urlsafe(24),
        "url": f"https://0m.ykno.ir/mcp/v{nxt}",
        "connected": False,
        "active": True
    }
    _save_vault(data)
    subprocess.run(["systemctl", "restart", "bzrg-mcp-hub"], check=False)
    return ch

def rotate_channel_token(ch: str) -> str:
    data = _load_vault()
    if ch not in data["channels"]:
        num = ch[4:] if ch.startswith("mcpv") else "1"
        data["channels"][ch] = {"version": f"v{num}", "url": f"https://0m.ykno.ir/mcp/v{num}", "connected": False, "active": True}
    new_tok = secrets.token_urlsafe(24)
    data["channels"][ch]["token"] = new_tok
    _save_vault(data)
    subprocess.run(["systemctl", "restart", "bzrg-mcp-hub"], check=False)
    return new_tok

def delete_channel(ch: str) -> bool:
    if ch == "mcpv1":
        return False
    data = _load_vault()
    if ch in data["channels"]:
        del data["channels"][ch]
        _save_vault(data)
        subprocess.run(["systemctl", "restart", "bzrg-mcp-hub"], check=False)
        return True
    return False

def set_channel_connected(ch: str, state: bool = True):
    data = _load_vault()
    if ch in data["channels"]:
        data["channels"][ch]["connected"] = state
        _save_vault(data)


def list_telegram_bots() -> list:
    from .bot_profile_sync import load_bot_profiles, read_bot_token
    out = []
    for prof in load_bot_profiles():
        tok = read_bot_token(prof)
        ep = Path(prof["env_path"])
        out.append({
            "bot": prof["bot"],
            "label": prof.get("label", prof["bot"]),
            "has_env": ep.exists() or bool(tok),
            "masked": _mask_secret(tok) if tok else "UNSET",
            "token": tok,
        })
    return out

def get_bot_token_by_name(bot_name: str) -> str:
    from .bot_profile_sync import get_bot_profile, read_bot_token
    prof = get_bot_profile(bot_name)
    if prof:
        return read_bot_token(prof)
    ep = Path("/srv/bzrg/bots") / bot_name / ".env"
    if ep.exists():
        for l in ep.read_text(encoding="utf-8", errors="ignore").splitlines():
            if l.startswith("BOT_TOKEN="):
                return l.split("=", 1)[1].strip()
    return ""

def update_bot_token(bot_name: str, new_token: str) -> str:
    from .bot_profile_sync import get_bot_profile, sync_telegram_bot_profile
    prof = get_bot_profile(bot_name)
    if prof:
        env_p = Path(prof["env_path"])
        key_name = prof.get("env_key", "BOT_TOKEN")
    else:
        env_p = Path("/srv/bzrg/bots") / bot_name / ".env"
        key_name = "BOT_TOKEN"
    if not env_p.parent.is_dir():
        return f"⚠️ بات <code>{bot_name}</code> یافت نشد."
    lines = env_p.read_text(encoding="utf-8").splitlines() if env_p.exists() else []
    found = False
    new_lines = []
    for l in lines:
        if l.startswith(f"{key_name}="):
            new_lines.append(f"{key_name}={new_token.strip()}")
            found = True
        else:
            new_lines.append(l)
    if not found:
        new_lines.append(f"{key_name}={new_token.strip()}")
    import os as _os
    env_p.parent.mkdir(parents=True, exist_ok=True)
    tmp = env_p.with_name(f".env.tmp.{_os.getpid()}")
    tmp.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    _os.replace(tmp, env_p)
    sync_res = sync_telegram_bot_profile(bot_name, new_token.strip())
    sync_note = " | پروفایل و کامندهای تلگرام همگام شد ✅" if sync_res.get("ok") else ""
    return f"✅ توکن بات <b>{bot_name}</b> در <code>{env_p.name}</code> ثبت شد (<code>{_mask_secret(new_token)}</code>){sync_note}."


PUB_SECRET_KEYS = {
    "pub_admin_bot_token": "توکن ربات ادمین عمومی (admin-bot)",
    "pub_public_bot_token": "توکن ربات عمومی (public-bot)",
    "pub_telegraph_token": "توکن انتشار Telegraph",
    "pub_github_token": "توکن انتشار GitHub Pages",
    "pub_admin_webhook_secret": "Secret وبهوک admin-bot",
    "pub_public_webhook_secret": "Secret وبهوک public-bot",
    "pub_registry_token": "توکن داخلی رجیستری و منشی",
    "pub_a2a_gateway_token": "توکن دروازه A2A",
    "pub_storage_bot_token": "توکن بات انبار رسانه (Media Vault)",
    "pub_storage_channel_id": "آیدی کانال خصوصی انبار رسانه",
    "pub_cloudflare_token": "توکن Cloudflare Pages/Access",
    "pub_storage_webhook_secret": "Secret وبهوک سپ‌بان (Storage Bot)",
}

VAULT_CATS = [
    ("tg", "📱 تلگرام"),
    ("gh", "🐙 گیت‌هاب"),
    ("cf", "☁️ کلادفلر"),
    ("tgph", "📰 تلگراف"),
    ("drv", "💾 درایو"),
    ("r9", "🧠 مدل‌ها"),
    ("ccil", "🏛 داخلی"),
]

def _swp_vm():
    import importlib.util
    sp = importlib.util.spec_from_file_location("swp_vault_manager", "/srv/bzrg/teams/atsh/swp/vault/vault_manager.py")
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod

PUB_META_FILE = Path("/srv/bzrg/teams/atsh/history/pub_vault_meta.json")
_PUB_SECRET_CACHE: dict[str, str] = {}

# (label, purpose, owner_service, origin)
_DEFAULT_PUB_META = {
    "pub_admin_bot_token": ("بات ادمین", "bot-token", "bzrg-dailybot", "tg"),
    "pub_public_bot_token": ("بات روزمرگی", "bot-token", "bzrg-dailybot", "tg"),
    "pub_storage_bot_token": ("بات سپ‌بان", "storage-bot", "bzrg-dailybot", "tg"),
    "pub_storage_channel_id": ("کانال انبار", "storage", "tg_storage", "tg"),
    "pub_admin_webhook_secret": ("سکرت ادمین", "webhook-secret", "bzrg-dailybot", "tg"),
    "pub_public_webhook_secret": ("سکرت روزمرگی", "webhook-secret", "bzrg-dailybot", "tg"),
    "pub_storage_webhook_secret": ("سکرت سپ‌بان", "webhook-secret", "bzrg-dailybot", "tg"),
    "pub_github_token": ("گیت‌هاب پیج", "publishing", "swp/session_hub", "gh"),
    "pub_cloudflare_token": ("کلادفلر پیج", "publishing", "pages", "cf"),
    "pub_telegraph_token": ("تلگراف نشر", "publishing", "daily-bot", "tgph"),
    "pub_registry_token": ("کلید رجیستری", "internal", "user-registry", "ccil"),
    "pub_a2a_gateway_token": ("دروازه A2A", "internal", "a2a-gateway", "ccil"),
}

def _short_btn(txt: str, max_len: int = 12) -> str:
    txt = (txt or "").strip()
    if len(txt) <= max_len:
        return txt
    return txt[:max_len].rstrip()

def _load_pub_meta() -> dict:
    meta = {}
    if PUB_META_FILE.exists():
        try:
            meta = json.loads(PUB_META_FILE.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    from datetime import datetime, timezone
    now_iso = datetime.now(timezone.utc).isoformat()
    changed = False
    for k, lbl in PUB_SECRET_KEYS.items():
        d = _DEFAULT_PUB_META.get(k, (lbl[:12], "secret", "uac", "ccil"))
        if k not in meta:
            meta[k] = {
                "label": d[0],
                "purpose": d[1],
                "owner_service": d[2],
                "origin": d[3],
                "created_at": now_iso,
                "rotated_at": "",
            }
            changed = True
        else:
            if not meta[k].get("origin"):
                meta[k]["origin"] = d[3]
                changed = True
            if not meta[k].get("owner_service"):
                meta[k]["owner_service"] = d[2]
                changed = True
            if not meta[k].get("purpose"):
                meta[k]["purpose"] = d[1]
                changed = True
            if not meta[k].get("created_at"):
                meta[k]["created_at"] = now_iso
                changed = True
    if changed:
        PUB_META_FILE.parent.mkdir(parents=True, exist_ok=True)
        PUB_META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta

def set_pub_meta_label(key: str, new_label: str) -> str:
    if key not in PUB_SECRET_KEYS:
        return "⚠️ کلید نامعتبر است."
    meta = _load_pub_meta()
    meta.setdefault(key, {})["label"] = new_label.strip()[:40]
    PUB_META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return f"✅ نام کلید به <b>{new_label.strip()[:40]}</b> تغییر یافت."

def get_pub_secret(key: str) -> str:
    try:
        val = _swp_vm().get_secret(key) or ""
        if val:
            _PUB_SECRET_CACHE[key] = val
            return val
    except Exception:
        pass
    if key in _PUB_SECRET_CACHE:
        return _PUB_SECRET_CACHE[key]
    try:
        import sqlite3
        conn = sqlite3.connect("/srv/bzrg/teams/atsh/swp/vault/secrets.db", timeout=15.0)
        row = conn.execute("SELECT cipher_b64 FROM secrets WHERE name=? AND category='pub_bots'", (key,)).fetchone()
        conn.close()
        if row:
            val = _swp_vm()._decrypt(row[0])
            if val:
                _PUB_SECRET_CACHE[key] = val
                return val
    except Exception:
        pass
    return ""

def set_pub_secret(key: str, val: str) -> str:
    if key not in PUB_SECRET_KEYS:
        return "⚠️ کلید نامعتبر است."
    val = (val or "").strip()
    if not val:
        return "⚠️ مقدار خالی است."
    _swp_vm().set_secret(key, "pub_bots", val)
    _PUB_SECRET_CACHE[key] = val
    from datetime import datetime, timezone
    meta = _load_pub_meta()
    meta.setdefault(key, {})["rotated_at"] = datetime.now(timezone.utc).isoformat()
    PUB_META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return f"✅ مقدار <b>{meta[key].get('label', key)}</b> (<code>{_mask_secret(val)}</code>) ثبت شد."

def generate_pub_webhook_secret(key: str) -> str:
    sec = secrets.token_urlsafe(24)
    _swp_vm().set_secret(key, "pub_bots", sec)
    _PUB_SECRET_CACHE[key] = sec
    from datetime import datetime, timezone
    meta = _load_pub_meta()
    meta.setdefault(key, {})["rotated_at"] = datetime.now(timezone.utc).isoformat()
    PUB_META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return sec

def _origin_back_cb(origin: str, default_cb: str = "uac:vlt:home") -> str:
    if origin.startswith("bot_"):
        bname = origin[4:]
        return f"uac:bot:{bname}:bots"
    if origin == "dcfg":
        return "uac:vlt:daily_cfg:pub"
    if origin == "vlt_tg":
        return "uac:vlt:cat:tg"
    if origin == "pub":
        return "uac:pub:home"
    return default_cb

def render_daily_bot_settings(notice: str = "", origin: str = "") -> tuple:
    reg_p = Path("/srv/bzrg/pyvd/bots_core/registry.json")
    reg = json.loads(reg_p.read_text(encoding="utf-8")) if reg_p.exists() else {}
    dcfg = reg.get("daily-bot", {})
    cur_bt = dcfg.get("bot_token_key", "pub_admin_bot_token")
    cur_ws = dcfg.get("webhook_secret_key", "pub_public_webhook_secret")
    cur_sb = dcfg.get("storage_bot_token_key", "pub_storage_bot_token")
    cur_sws = dcfg.get("storage_webhook_secret_key", "pub_storage_webhook_secret")
    meta = _load_pub_meta()
    lines = ["⚙️ <b>[تنظیمات بات روزمرگی (فقط ارجاع)]</b>"]
    if notice:
        lines.append(f"<i>{notice}</i>")
    lines.append(f"• 🤖 <b>توکن بات:</b> <code>{cur_bt}</code> ({meta.get(cur_bt, {}).get('label', '')})")
    lines.append(f"• 🔐 <b>سکرت وب‌هوک:</b> <code>{cur_ws}</code> ({meta.get(cur_ws, {}).get('label', '')})")
    lines.append(f"• 📦 <b>بات انبار:</b> <code>{cur_sb}</code> ({meta.get(cur_sb, {}).get('label', '')})")
    lines.append(f"• 🛡 <b>سکرت سپ‌بان:</b> <code>{cur_sws}</code> ({meta.get(cur_sws, {}).get('label', '')})")
    lines.append("\n<i>این صفحه فقط ارجاع‌های registry.json را تغییر می‌دهد؛ مدیریت مقادیر در مخزن تلگرام است.</i>")
    btns = []
    bt_row = [{"text": _short_btn(("✅" if cur_bt == k else "") + meta.get(k, {}).get("label", k)), "callback_data": f"uac:vlt:dcfg:bot_token_key:{k}"} for k, m in meta.items() if m.get("purpose") == "bot-token"]
    if bt_row:
        btns.append(bt_row[:3])
    ws_row = [{"text": _short_btn(("✅" if cur_ws == k else "") + meta.get(k, {}).get("label", k)), "callback_data": f"uac:vlt:dcfg:webhook_secret_key:{k}"} for k, m in meta.items() if m.get("purpose") == "webhook-secret"]
    if ws_row:
        btns.append(ws_row[:3])
    sb_row = [{"text": _short_btn(("✅" if cur_sb == k else "") + meta.get(k, {}).get("label", k)), "callback_data": f"uac:vlt:dcfg:storage_bot_token_key:{k}"} for k, m in meta.items() if m.get("purpose") in ("storage-bot", "bot-token")]
    if sb_row:
        btns.append(sb_row[:3])
    from .retention_engine import load_retention_config
    rcfg = load_retention_config().get("bots", {}).get("daily-bot", {"cold": "weekly", "clean": "weekly", "max_days": 30})
    lines.append(f"\n⚙️ <b>نگهداری تاریخچه:</b> cold=<code>{rcfg['cold']}</code> | clean=<code>{rcfg['clean']}</code> | max={rcfg['max_days']}d")
    btns.append([{"text": f"❄️ {rcfg['cold']}", "callback_data": "uac:vlt:ret_cyc:daily-bot:cold"}, {"text": f"🧹 {rcfg['clean']}", "callback_data": "uac:vlt:ret_cyc:daily-bot:clean"}])
    btns.append([{"text": "🔑 مخزن", "callback_data": "uac:vlt:cat:tg:dcfg"}, {"text": "🤖 صفحه بات", "callback_data": "uac:bot:daily-bot:dcfg"}])
    btns.append([{"text": "⬅️ بازگشت", "callback_data": _origin_back_cb(origin, "uac:vlt:home")}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}])
    return "\n".join(lines), {"inline_keyboard": btns}

def render_pub_ren_menu(origin: str = "") -> tuple:
    meta = _load_pub_meta()
    lines = ["✏️ <b>[تغییر نام انسانی کلیدها]</b>\n<i>کلید مورد نظر را انتخاب کنید:</i>\n"]
    btns = []
    row = []
    for k in PUB_SECRET_KEYS:
        m = meta.get(k, {})
        lbl = m.get("label", k)
        own = m.get("owner_service", "-")
        lines.append(f"• <b>{lbl}</b> [<code>{own}</code>]")
        row.append({"text": _short_btn(f"✏️ {lbl}"), "callback_data": f"uac:vlt:pub_ren:{k}:{origin}"})
        if len(row) == 2:
            btns.append(row)
            row = []
    if row:
        btns.append(row)
    btns.append([{"text": "⬅️ بازگشت", "callback_data": _origin_back_cb(origin, "uac:vlt:home")}])
    return "\n".join(lines), {"inline_keyboard": btns}

def render_vault_key_detail(cat: str, key_id: str, origin: str = "") -> tuple:
    meta = _load_pub_meta()
    data = _load_vault()
    lines = ["🔐 <b>[جزئیات کلید خزانه]</b>\n"]
    btns = []

    if key_id in PUB_SECRET_KEYS:
        m = meta.get(key_id, {})
        val = get_pub_secret(key_id)
        lines.extend([
            f"• <b>نام:</b> {m.get('label', key_id)}",
            f"• <b>شناسه کد:</b> <code>{key_id}</code>",
            f"• <b>سرویس مالک:</b> <code>{m.get('owner_service', '-')}</code>",
            f"• <b>کاربرد:</b> <code>{m.get('purpose', '-')}</code>",
            f"• <b>ایجاد:</b> <code>{(m.get('created_at') or '-')[:19]}</code>",
            f"• <b>چرخش:</b> <code>{(m.get('rotated_at') or '-')[:19]}</code>",
            f"• <b>مقدار:</b> <code>{_mask_secret(val)}</code>",
        ])
        act_row = [{"text": "🔑 تغییر", "callback_data": f"uac:vlt:pub_ask:{key_id}"}]
        if m.get("purpose") in ("webhook-secret", "internal"):
            act_row.append({"text": "🔄 ساخت", "callback_data": f"uac:vlt:pub_sec:{key_id}"})
        act_row.append({"text": "✏️ نام", "callback_data": f"uac:vlt:pub_ren:{key_id}:{origin}"})
        btns.append(act_row)
        if m.get("owner_service") == "bzrg-dailybot":
            btns.append([{"text": "🤖 صفحه بات", "callback_data": f"uac:bot:daily-bot:vlt_{cat}"}])
    elif key_id.startswith("swp:"):
        alias = key_id.split(":", 1)[1]
        accs = {a["alias"]: a for a in list_swp_vault_accounts()}
        acc = accs.get(alias, {})
        prov = acc.get("provider", "-")
        user = (acc.get("config") or {}).get("username") or (acc.get("config") or {}).get("remote") or "-"
        lines.extend([
            f"• <b>نام:</b> {acc.get('label') or alias}",
            f"• <b>شناسه کد:</b> <code>{alias}</code>",
            f"• <b>سرویس مالک:</b> <code>swp/{prov}</code>",
            f"• <b>حساب:</b> <code>{user}</code>",
            f"• <b>مقدار:</b> <code>{acc.get('masked_secret', '***')}</code>",
        ])
        if prov == "github":
            btns.append([{"text": "🔑 تغییر", "callback_data": f"uac:vlt:swp_ask:{alias}"}])
    elif key_id.startswith("bot:"):
        bname = key_id.split(":", 1)[1]
        tok = get_bot_token_by_name(bname)
        lines.extend([
            f"• <b>نام:</b> بات {bname}",
            f"• <b>شناسه کد:</b> <code>{bname}</code>",
            f"• <b>سرویس مالک:</b> <code>{bname}</code>",
            f"• <b>مقدار:</b> <code>{_mask_secret(tok)}</code>",
        ])
        btns.append([
            {"text": "📋 کپی", "callback_data": f"uac:vlt:showbot:{bname}"},
            {"text": "🔑 تغییر", "callback_data": f"uac:vlt:bot_ask:{bname}"},
            {"text": "🤖 صفحه بات", "callback_data": f"uac:bot:{bname}:vlt_{cat}"},
        ])
    elif key_id.startswith("mcp:"):
        ch = key_id.split(":", 1)[1]
        info = data.get("channels", {}).get(ch, {})
        lines.extend([
            f"• <b>نام:</b> کانال {ch}",
            f"• <b>شناسه کد:</b> <code>{ch}</code>",
            f"• <b>سرویس مالک:</b> <code>bzrg-mcp-hub</code>",
            f"• <b>مقدار:</b> <code>{_mask_secret(info.get('token', ''))}</code>",
        ])
        r = [{"text": "📋 کپی", "callback_data": f"uac:vlt:show:{ch}"}, {"text": "🔄 چرخش", "callback_data": f"uac:vlt:askrot:{ch}"}]
        if ch != "mcpv1":
            r.append({"text": "🗑 حذف", "callback_data": f"uac:vlt:askdel:{ch}"})
        btns.append(r)
    elif key_id.startswith("r9:"):
        sub = key_id.split(":", 1)[1]
        r9_val = data.get(sub, "") or data.get("9router_key", "")
        if sub == "pub_9router_key":
            r9_val = get_pub_secret("pub_9router_key") or r9_val
        lines.extend([
            f"• <b>نام:</b> {'کلید 9Router' if '9router' in sub else 'کلید آداپتور MCP'}",
            f"• <b>شناسه کد:</b> <code>{sub}</code>",
            f"• <b>سرویس مالک:</b> <code>9router</code>",
            f"• <b>مقدار:</b> <code>{_mask_secret(str(r9_val))}</code>",
        ])
        if "adapter" in sub:
            btns.append([{"text": "🔄 چرخش", "callback_data": "uac:vault:rot_adp"}])
        else:
            btns.append([{"text": "🔑 تغییر", "callback_data": "uac:vault:ask_r9"}])
    else:
        lines.append(f"⚠️ کلید <code>{key_id}</code> یافت نشد.")

    btns.append([{"text": "⬅️ بازگشت", "callback_data": f"uac:vlt:cat:{cat}:{origin}"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}])
    return "\n".join(lines), {"inline_keyboard": btns}

def render_vault_home(cat: str = "home", origin: str = "") -> tuple:
    data = _load_vault()
    meta = _load_pub_meta()

    def _pub_cat_view(c_code: str, title: str, extra_rows=None, bot_btn: bool = False):
        lines = [f"{title}\n<i>برای مشاهده شناسه کد و عملیات، روی کلید کلیک کنید:</i>\n"]
        btns = []
        row = []
        for k, m in meta.items():
            if m.get("origin") == c_code:
                lbl = m.get("label", k)
                own = m.get("owner_service", "-")
                cur = get_pub_secret(k)
                lines.append(f"• <b>{lbl}</b> [<code>{own}</code>]: <code>{_mask_secret(cur)}</code>")
                row.append({"text": _short_btn(f"🔑 {lbl}"), "callback_data": f"uac:vlt:kdet:{c_code}:{k}:{origin}"})
                if len(row) == 2:
                    btns.append(row)
                    row = []
        if row:
            btns.append(row)
        if extra_rows:
            for item_lbl, own, masked, cb_key in extra_rows:
                lines.append(f"• <b>{item_lbl}</b> [<code>{own}</code>]: <code>{masked}</code>")
                btns.append([{"text": _short_btn(f"🔑 {item_lbl}"), "callback_data": f"uac:vlt:kdet:{c_code}:{cb_key}:{origin}"}])
        if bot_btn:
            btns.append([{"text": "🤖 صفحه بات", "callback_data": f"uac:bot:daily-bot:vlt_{c_code}"}])
        btns.append([{"text": "⬅️ بازگشت", "callback_data": _origin_back_cb(origin, "uac:vlt:home")}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}])
        return "\n".join(lines), {"inline_keyboard": btns}

    if cat in ("tg", "pub"):
        tg_bots = [{"label": f"بات {b['bot']}", "own": b["bot"], "masked": b["masked"], "cb": f"bot:{b['bot']}"} for b in list_telegram_bots() if b["has_env"]]
        extra = [(x["label"], x["own"], x["masked"], x["cb"]) for x in tg_bots]
        return _pub_cat_view("tg", "📱 <b>[خزانه · تلگرام]</b>", extra_rows=extra, bot_btn=True)

    if cat == "gh":
        swp_accs = [a for a in list_swp_vault_accounts() if a.get("provider") == "github"]
        extra = [(a.get("label") or a["alias"], (a.get("config") or {}).get("username") or "github", a.get("masked_secret", "***"), f"swp:{a['alias']}") for a in swp_accs]
        return _pub_cat_view("gh", "🐙 <b>[خزانه · گیت‌هاب]</b>", extra_rows=extra)

    if cat == "cf":
        return _pub_cat_view("cf", "☁️ <b>[خزانه · کلادفلر]</b>")

    if cat == "tgph":
        return _pub_cat_view("tgph", "📰 <b>[خزانه · تلگراف]</b>")

    if cat == "drv":
        swp_accs = [a for a in list_swp_vault_accounts() if a.get("provider") != "github"]
        extra = [(a.get("label") or a["alias"], (a.get("config") or {}).get("remote") or "rclone", a.get("masked_secret", "***"), f"swp:{a['alias']}") for a in swp_accs]
        return _pub_cat_view("drv", "💾 <b>[خزانه · درایو و رکلون]</b>", extra_rows=extra)

    if cat == "r9":
        r9_items = [
            ("کلید 9Router", "9router", _mask_secret(str(data.get("9router_key", ""))), "r9:9router_key"),
            ("کلید آداپتور", "bzrg-mcp-hub", _mask_secret(str(data.get("adapter_key", ""))), "r9:adapter_key"),
        ]
        return _pub_cat_view("r9", "🧠 <b>[خزانه · مدل‌ها (9Router)]</b>", extra_rows=r9_items)

    if cat == "ccil":
        chs = sorted(data.get("channels", {}).keys(), key=lambda x: int(x[4:]) if x.startswith("mcpv") and x[4:].isdigit() else 99)
        extra = [(f"کانال {ch}", "bzrg-mcp-hub", _mask_secret(data["channels"][ch].get("token", "")), f"mcp:{ch}") for ch in chs]
        t, kb = _pub_cat_view("ccil", "🏛 <b>[خزانه · داخلی CCIL]</b>", extra_rows=extra)
        kb["inline_keyboard"].insert(-1, [{"text": "➕ کانال MCP", "callback_data": "uac:vlt:new"}])
        return t, kb

    # Home: 7 categories grouped by origin
    swp_accs = list_swp_vault_accounts()
    gh_cnt = len([a for a in swp_accs if a.get("provider") == "github"]) + len([k for k, m in meta.items() if m.get("origin") == "gh"])
    drv_cnt = len([a for a in swp_accs if a.get("provider") != "github"])
    tg_cnt = len([k for k, m in meta.items() if m.get("origin") == "tg"]) + len([b for b in list_telegram_bots() if b["has_env"]])
    cf_cnt = len([k for k, m in meta.items() if m.get("origin") == "cf"])
    tgph_cnt = len([k for k, m in meta.items() if m.get("origin") == "tgph"])
    ccil_cnt = len([k for k, m in meta.items() if m.get("origin") == "ccil"]) + len(data.get("channels", {}))
    txt = (
        "🔑 <b>[خزانه یکپارچه بر اساس مبدأ]</b>\n"
        "<i>مقادیر حساس مخفی هستند؛ برای جزئیات و شناسه کد، دسته را باز کنید:</i>\n\n"
        f"• 📱 <b>تلگرام:</b> {tg_cnt} کلید\n"
        f"• 🐙 <b>گیت‌هاب:</b> {gh_cnt} کلید\n"
        f"• ☁️ <b>کلادفلر:</b> {cf_cnt} کلید\n"
        f"• 📰 <b>تلگراف:</b> {tgph_cnt} کلید\n"
        f"• 💾 <b>درایو/رکلون:</b> {drv_cnt} حساب\n"
        f"• 🧠 <b>مدل‌ها (9Router):</b> ۲ کلید\n"
        f"• 🏛 <b>داخلی CCIL:</b> {ccil_cnt} کلید"
    )
    kb = {"inline_keyboard": [
        [{"text": "📱 تلگرام", "callback_data": "uac:vlt:cat:tg"}, {"text": "🐙 گیت‌هاب", "callback_data": "uac:vlt:cat:gh"}],
        [{"text": "☁️ کلادفلر", "callback_data": "uac:vlt:cat:cf"}, {"text": "📰 تلگراف", "callback_data": "uac:vlt:cat:tgph"}],
        [{"text": "💾 درایو", "callback_data": "uac:vlt:cat:drv"}, {"text": "🧠 مدل‌ها", "callback_data": "uac:vlt:cat:r9"}],
        [{"text": "🏛 داخلی", "callback_data": "uac:vlt:cat:ccil"}, {"text": "✏️ نام‌ها", "callback_data": "uac:vlt:pub_ren_menu"}],
        [{"text": "⚙️ بات روز", "callback_data": "uac:vlt:daily_cfg"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}],
    ]}
    return txt, kb
