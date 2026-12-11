import os
import json, os, re, secrets, subprocess
from pathlib import Path
from .battery_tehran import ALL_CHANNELS, ensure_channel_token, provision_channel

UAC_ENV = Path("/srv/bzrg/teams/atsh/uac/.env")
HUB_ENV = Path("/srv/bzrg/pyvd/mcp-hub/.env")
ADP_ENV = Path("/srv/bzrg/pyvd/maus-adapter/.env")
OMB_CFG = Path("/srv/bzrg/openmausbot-data/config.json")

def _read_env_val(p: Path, key: str) -> str:
    if not p.exists():
        return ""
    for l in p.read_text(encoding="utf-8").splitlines():
        if l.startswith(f"{key}="):
            return l.split("=", 1)[1].strip()
    return ""

def _set_env_val(p: Path, key: str, val: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    lines = [l for l in lines if not l.startswith(f"{key}=")]
    lines.append(f"{key}={val}")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(p, 0o600)

def _mask(tok: str) -> str:
    if not tok:
        return "تنظیم‌نشده"
    if len(tok) <= 12:
        return tok[:4] + "***"
    return f"{tok[:10]}...{tok[-4:]}"

def rotate_r9_key(new_key: str) -> str:
    new_key = new_key.strip()
    _set_env_val(UAC_ENV, "R9_API_KEY", new_key)
    pat = re.compile(r"sk-[a-f0-9]{16}-[A-Za-z0-9_-]+")
    cnt = 0
    for p in Path("/srv/bzrg").rglob("*"):
        if not p.is_file() or p.suffix not in (".env", ".json", ".py", ".yaml", ".yml"):
            continue
        try:
            txt = p.read_text(encoding="utf-8")
            if pat.search(txt):
                nt = pat.sub(new_key, txt)
                if nt != txt:
                    p.write_text(nt, encoding="utf-8")
                    cnt += 1
        except Exception:
            pass
    subprocess.run(["systemctl", "restart", "bzrg-maus-adapter", "openmausbot", "bzrg-uac", "bzrg-muss-spokesperson"], check=False)
    return f"✅ کلید جدید 9Router ثبت و در {cnt} فایل همگام شد."

def rotate_adapter_key() -> str:
    new_tok = "sk-ccil-adp-" + secrets.token_hex(16)
    _set_env_val(ADP_ENV, "MAUS_ADAPTER_TOKEN", new_tok)
    if OMB_CFG.exists():
        cfg = json.loads(OMB_CFG.read_text(encoding="utf-8"))
        cfg.setdefault("openaiCompat", {})["key"] = new_tok
        OMB_CFG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    subprocess.run(["systemctl", "restart", "bzrg-maus-adapter", "openmausbot"], check=False)
    masked = new_tok[:14] + "..." + new_tok[-4:]
    return f"✅ توکن جدید MausAdapter ساخته و همگام شد (<code>{masked}</code>) — مقدار کامل در فایل امن سرویس ذخیره شد."

def regenerate_mcp_channel(ch: str) -> dict:
    num = ch.replace("mcpv", "")
    new_tok = f"ccil-{ch}-{secrets.token_hex(12)}"
    _set_env_val(HUB_ENV, f"MCP_V{num}_TOKEN", new_tok)
    info = provision_channel(ch)
    subprocess.run(["systemctl", "restart", "bzrg-mcp-hub"], check=False)
    return info

def render_vault_home():
    r9_k = _read_env_val(UAC_ENV, "R9_API_KEY")
    adp_k = _read_env_val(ADP_ENV, "MAUS_ADAPTER_TOKEN")
    txt = (
        "🔑 <b>[خزانه مرکزی توکن‌ها و اتصال اکانت‌ها]</b>\n\n"
        f"🌐 <b>کلید 9Router:</b> <code>{_mask(r9_k)}</code>\n"
        f"🔌 <b>توکن MausAdapter:</b> <code>{_mask(adp_k)}</code>\n\n"
        "<i>برای دریافت آدرس و توکن آماده اتصال هر اکانت Muse (mcpv1 تا mcpv15) روی شماره کانال بزنید یا کلیدهای مرکزی را مدیریت کنید:</i>"
    )
    r_ch1 = [{"text": f"v{i}", "callback_data": f"uac:vault:ch:mcpv{i}"} for i in range(1, 6)]
    r_ch2 = [{"text": f"v{i}", "callback_data": f"uac:vault:ch:mcpv{i}"} for i in range(6, 11)]
    r_ch3 = [{"text": f"v{i}", "callback_data": f"uac:vault:ch:mcpv{i}"} for i in range(11, 16)]
    kb = {"inline_keyboard": [
        r_ch1, r_ch2, r_ch3,
        [{"text": "✏️ ثبت کلید جدید 9Router", "callback_data": "uac:vault:ask_r9"}, {"text": "🔄 چرخش توکن Adapter", "callback_data": "uac:vault:rot_adp"}],
        [{"text": "🏠 خانه", "callback_data": "uac:menu:home"}],
    ]}
    return txt, kb

def render_vault_channel(ch: str):
    num = ch.replace("mcpv", "")
    tok = ensure_channel_token(ch)
    url = f"https://0m.ykno.ir/mcp/v{num}"
    txt = (
        f"🔗 <b>[اطلاعات اتصال استاندارد کانال {ch}]</b>\n\n"
        "آدرس پایه کانال (بدون توکن در تاریخچه چت):\n\n"
        f"<code>{url}</code>\n\n"
        "<i>برای دریافت توکن موقت با حذف خودکار، از دکمه زیر یا خزانه امن استفاده کنید.</i>"
    )
    kb = {"inline_keyboard": [
        [{"text": "✅ فعال‌سازی و آماده‌سازی این کانال", "callback_data": f"uac:vault:prov:{ch}"}],
        [{"text": "🔄 بازتولید توکن جدید (Rotation)", "callback_data": f"uac:vault:regen:{ch}"}],
        [{"text": "🔙 بازگشت به خزانه", "callback_data": "uac:vault:home"}],
    ]}
    return txt, kb
