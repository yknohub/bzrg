import os as _os
def _atomic_write(p, txt: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp.{_os.getpid()}")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(txt); f.flush(); _os.fsync(f.fileno())
    _os.replace(tmp, p)
import json, secrets, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .r9_quota import get_r9_quota_summary

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
DAYS_FA = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه", "شنبه", "یک‌شنبه"]
CH_BASE = Path("/var/lib/bzrg/.ch")
ACTIVE_FILE = CH_BASE / "active_channel.txt"
SHIFT_FILE = CH_BASE / "active_shift.json"
ALL_CHANNELS = [f"mcpv{i}" for i in range(1, 16)]

DEFAULTS = {
    f"mcpv{i}": {
        "reset_wd": None,
        "reset_h": None,
        "reset_m": None,
        "used_pct": None,
        "extra_used": None,
        "extra_total": None,
        "configured": i in (1, 2),
        "connected": False,
    }
    for i in range(1, 16)
}

def get_active_channel() -> str:
    if ACTIVE_FILE.exists():
        val = ACTIVE_FILE.read_text(encoding="utf-8").strip()
        if val in DEFAULTS:
            return val
    return "mcpv1"

def get_active_shift() -> list:
    if SHIFT_FILE.exists():
        try:
            d = json.loads(SHIFT_FILE.read_text(encoding="utf-8"))
            if isinstance(d.get("shift"), list) and d["shift"]:
                return d["shift"][:2]
        except Exception:
            pass
    return [get_active_channel()]

def set_active_shift(channels: list):
    valid = [c for c in channels if c in DEFAULTS][:2]
    if not valid:
        return
    CH_BASE.mkdir(parents=True, exist_ok=True)
    _atomic_write(SHIFT_FILE, json.dumps({"shift": valid, "updated_at": datetime.now(TEHRAN_TZ).isoformat()}, ensure_ascii=False))
    set_active_channel(valid[0])

def ensure_channel_token(ch: str) -> str:
    env_p = Path("/srv/bzrg/pyvd/mcp-hub/.env")
    num = ch.replace("mcpv", "")
    key_name = f"MCP_V{num}_TOKEN"
    lines = env_p.read_text(encoding="utf-8").splitlines() if env_p.exists() else []
    for l in lines:
        if l.startswith(f"{key_name}="):
            return l.split("=", 1)[1].strip()
    tok = f"ccil-{ch}-{secrets.token_hex(12)}"
    lines.append(f"{key_name}={tok}")
    _atomic_write(env_p, "\n".join(lines) + "\n")
    return tok

def provision_channel(ch: str) -> dict:
    if ch not in DEFAULTS:
        return {"ok": False, "error": "invalid_channel"}
    tok = ensure_channel_token(ch)
    m = save_channel_manifest(ch, {
        "configured": True,
        "connected": True,
    })
    return {
        "ok": True,
        "channel": ch,
        "mcp_url": f"https://0m.ykno.ir/mcp/v{ch.replace('mcpv','')}?token={tok}",
        "manifest": m,
    }

def set_active_channel(ch: str):
    if ch not in DEFAULTS:
        return
    CH_BASE.mkdir(parents=True, exist_ok=True)
    _atomic_write(ACTIVE_FILE, ch)
    rp = Path("/srv/bzrg/pyvd/mcp-hub/mcp_routes.json")
    if rp.exists():
        d = json.loads(rp.read_text(encoding="utf-8"))
        if "gw" in d.get("backends", {}):
            d["backends"]["gw"]["url"] = f"http://127.0.77.1:7100/mcp/v1?channel={ch}"
            _atomic_write(rp, json.dumps(d, indent=2, ensure_ascii=False))

def load_channel_manifest(ch: str) -> dict:
    p = CH_BASE / ch / "manifest.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    base = dict(DEFAULTS.get(ch, DEFAULTS["mcpv1"]), channel=ch)
    if p.exists():
        try:
            base.update(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            pass
    else:
        _atomic_write(p, json.dumps(base, ensure_ascii=False, indent=2))
    return base

def save_channel_manifest(ch: str, updates: dict) -> dict:
    m = load_channel_manifest(ch)
    m.update(updates)
    _atomic_write(CH_BASE / ch / "manifest.json", json.dumps(m, ensure_ascii=False, indent=2))
    return m

def _fmt_tok_detail(v: float) -> str:
    n = int(v or 0)
    exact = f"{n:,}"
    if n >= 1_000_000_000:
        short = f"{n/1_000_000_000:.2f}B".rstrip("0").rstrip(".")
    elif n >= 1_000_000:
        short = f"{n/1_000_000:.2f}M".rstrip("0").rstrip(".")
    elif n >= 1_000:
        short = f"{n/1_000:.1f}K".rstrip("0").rstrip(".")
    else:
        return exact
    return f"{short} ({exact})"

def _load_audit_state() -> dict:
    ap = Path("/srv/bzrg/teams/atsh/history/battery_audit_requests.json")
    if ap.exists():
        try:
            return json.loads(ap.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}

def get_channel_step(ch: str) -> int:
    m = load_channel_manifest(ch)
    last_ms = int(m.get("last_poll_ms", 0) or 0)
    if last_ms <= 0:
        return 3
    age_min = (time.time() * 1000.0 - last_ms) / 60000.0
    if age_min < 10.0:
        return 1
    if age_min < 120.0:
        return 2
    return 3

def _format_channel_status_line(ch: str, active_ch: str, rep: dict, audit_st: dict = None) -> str:
    lrm = chr(0x200E)
    conn = bool(rep.get("connected", False))
    if not conn:
        return f"{lrm}⚫ <code>{ch}</code> | LOCKED (Awaiting Muse)"
    ex_tot_raw = rep.get("extra_total")
    ex_used_raw = rep.get("extra_used")
    ex_tot = int(float(ex_tot_raw)) if ex_tot_raw is not None else None
    ex_used = int(float(ex_used_raw)) if ex_used_raw is not None else 0
    ex_rem = max(0, ex_tot - ex_used) if ex_tot is not None else 0
    used_pct = rep.get("used_pct")
    fair_pct = rep.get("fair_pct")

    if ch == active_ch:
        st = "ACTIVE+EX" if (used_pct is not None and float(used_pct) >= 100.0 and ex_rem > 0) else "ACTIVE"
        dot = "🟢"
    else:
        st = "READY+EX" if (used_pct is not None and float(used_pct) >= 100.0 and ex_rem > 0) else "READY"
        dot = "⚪"

    wd_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    if rep.get("reset_wd") is not None and rep.get("reset_h") is not None and rep.get("reset_m") is not None:
        r_wd = wd_names[int(rep["reset_wd"]) % 7]
        r_hm = f"{int(rep['reset_h']):02d}:{int(rep['reset_m']):02d}"
        r_str = f"R:{r_wd} {r_hm}"
    else:
        r_str = "R:UNSET"

    pct_str = f"{float(used_pct):.0f}%" if used_pct is not None else "UNSET"
    fair_str = f"{float(fair_pct):.0f}%" if fair_pct is not None else "UNSET"

    last_ms = int(rep.get("last_poll_ms", 0) or 0)
    poll_sec = int(rep.get("poll_interval_sec", 60) or 60)
    if last_ms > 0:
        nxt_dt = datetime.fromtimestamp((last_ms / 1000.0) + poll_sec, tz=TEHRAN_TZ)
        nxt_str = f" | Next:{nxt_dt.strftime('%H:%M:%S')}"
    else:
        nxt_str = ""

    ex_str = f"EX:{_fmt_tok_detail(ex_used)} / {_fmt_tok_detail(ex_tot)}" if (ex_tot is not None and ex_tot > 0) else "EX:UNSET"
    ast = (audit_st or {}).get(ch, {}).get("status", "")
    ast_badge = " ⏳" if ast == "pending" else (" ✅" if ast == "completed" else (" ❌" if ast == "hub_offline" else ""))
    ver_raw = rep.get("protocol_version")
    ver_tag = f"v{ver_raw}" if ver_raw else "v-"
    step_num = get_channel_step(ch)
    ver_tag = f"{ver_tag}|S{step_num}"
    return f"{lrm}{dot} <code>{ch}</code> [{st}|{ver_tag}] {pct_str}/{fair_str} | {r_str}{nxt_str}{ast_badge}\n{lrm}   └ {ex_str}"

def get_battery_report(ch: str) -> dict:
    from funcs.vault_manager import _load_vault
    v_chs = _load_vault().get("channels", {})
    v_info = v_chs.get(ch, {})
    m = load_channel_manifest(ch)

    raw_used = m.get("used_pct")
    used_pct = float(raw_used) if raw_used is not None else None

    r_wd_raw = m.get("reset_wd")
    r_h_raw = m.get("reset_h")
    r_m_raw = m.get("reset_m")

    if r_wd_raw is not None and r_h_raw is not None and r_m_raw is not None:
        r_wd = int(r_wd_raw) % 7
        r_h = int(r_h_raw) % 24
        r_m = int(r_m_raw) % 60
        now_teh = datetime.now(TEHRAN_TZ)
        days_back = (now_teh.weekday() - r_wd) % 7
        last_reset = (now_teh - timedelta(days=days_back)).replace(hour=r_h, minute=r_m, second=0, microsecond=0)
        if last_reset > now_teh:
            last_reset -= timedelta(days=7)
        last_reset_iso = last_reset.isoformat()
        if m.get("last_reset_applied") != last_reset_iso and int(m.get("last_poll_ms", 0) or 0) > 0:
            last_poll_dt = datetime.fromtimestamp(int(m["last_poll_ms"]) / 1000.0, tz=TEHRAN_TZ)
            if last_poll_dt >= last_reset:
                save_channel_manifest(ch, {"last_reset_applied": last_reset_iso})
            elif m.get("last_reset_applied") and last_reset > datetime.fromisoformat(m["last_reset_applied"]):
                used_pct = 0.0
                save_channel_manifest(ch, {"used_pct": 0.0, "last_reset_applied": last_reset_iso})
            elif not m.get("last_reset_applied"):
                save_channel_manifest(ch, {"last_reset_applied": last_reset_iso})
        elapsed_sec = max(0.0, (now_teh - last_reset).total_seconds())
        personal_day = min(7, int(elapsed_sec // 86400) + 1)
        win_idx = min(56, int(elapsed_sec // 10800) + 1)
        fair_pct = round((win_idx / 56.0) * 100.0, 1)
        window_str = f"{win_idx}/56"
        deviation_pct = round(used_pct - fair_pct, 1) if used_pct is not None else None
    else:
        r_wd = r_h = r_m = None
        personal_day = None
        fair_pct = None
        window_str = "UNSET"
        deviation_pct = None

    conn = bool(v_info.get("connected", False)) and bool(m.get("connected", True))
    ex_tot_raw = m.get("extra_total")
    ex_used_raw = m.get("extra_used")
    ex_tot = float(ex_tot_raw) if ex_tot_raw is not None else None
    ex_used = float(ex_used_raw) if ex_used_raw is not None else None

    return {
        "channel": ch,
        "used_pct": used_pct,
        "fair_pct": fair_pct,
        "deviation_pct": deviation_pct,
        "personal_day": personal_day,
        "reset_wd": r_wd,
        "reset_h": r_h,
        "reset_m": r_m,
        "last_poll_ms": int(m.get("last_poll_ms", 0) or 0),
        "poll_interval_sec": int(m.get("poll_interval_sec", 60) or 60),
        "connected": conn,
        "extra_total": ex_tot,
        "extra_used": ex_used,
        "window": window_str,
        "configured": ch in v_chs,
        "protocol_version": m.get("protocol_version"),
    }

def render_channels():
    from funcs.vault_manager import _load_vault
    v_chs = _load_vault().get("channels", {})
    channels = sorted(v_chs.keys(), key=lambda x: int(x[4:]) if x.startswith("mcpv") and x[4:].isdigit() else 99)
    if not channels:
        channels = ["mcpv1", "mcpv2"]
    active_ch = get_active_channel()
    if active_ch not in channels:
        active_ch = channels[0]
    audit_st = _load_audit_state()
    pending_chs = [c for c in channels if audit_st.get(c, {}).get("status") == "pending"]
    done_chs = [c for c in channels if audit_st.get(c, {}).get("status") == "completed"]
    audit_parts = []
    if done_chs:
        audit_parts.append("✅ آپدیت شد: " + ", ".join(done_chs))
    if pending_chs:
        audit_parts.append("⏳ در انتظار پاسخ: " + ", ".join(pending_chs))
    lines = [
        "🔋 <b>[مدیریت باتری و کانال‌های متصل MCP]</b>",
        f"⚡ شیفت بیدار: <code>{active_ch}</code> | پچ: <code>ccil-sync v2.2.0</code> | {len(channels)} کانال",
    ]
    if audit_parts:
        lines.append("📡 " + " | ".join(audit_parts))
    lines.append("")
    btn_rows, cur_row = [], []
    for ch in channels:
        rep = get_battery_report(ch)
        lines.append(_format_channel_status_line(ch, active_ch, rep, audit_st))
        lbl = f"✅ {ch}" if ch == active_ch else (f"⚪ {ch}" if rep["connected"] else f"🔒 {ch}")
        cur_row.append({"text": lbl, "callback_data": f"uac:bat:sel:{ch}"})
        if len(cur_row) == 3:
            btn_rows.append(cur_row)
            cur_row = []
    if cur_row:
        btn_rows.append(cur_row)
    btn_rows.append([
        {"text": "⏭ پیشنهاد شیفت بعدی", "callback_data": "uac:bat:next"},
        {"text": "💤 خواب همه (توقف)", "callback_data": "uac:bat:sleep"},
    ])
    btn_rows.append([
        {"text": "📡 استعلام زنده از میوزها", "callback_data": "uac:bat:audit"},
        {"text": "🔄 رفرش پنل", "callback_data": "uac:bat:view"},
    ])
    btn_rows.append([
        {"text": "🏠 خانه", "callback_data": "uac:menu:home"},
    ])
    return chr(10).join(lines), {"inline_keyboard": btn_rows}
