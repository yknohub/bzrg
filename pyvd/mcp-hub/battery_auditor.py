#!/usr/bin/env python3
import importlib.util, json, os, sys, time, urllib.request
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/pyvd")
sys.path.insert(0, "/srv/bzrg/teams/atsh/uac")
from funcs.battery_tehran import get_active_channel
from shared.brain import enqueue_to_muse

VAULT_P = Path("/srv/bzrg/teams/atsh/history/mcp_vault.json")
AUDIT_STATE_P = Path("/srv/bzrg/teams/atsh/history/battery_audit_requests.json")
CH_BASE = Path("/var/lib/bzrg/.ch")

def _atomic_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

def _probe_hub() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.77.1:7101/health", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False

def _get_gw_token() -> str:
    try:
        sp = importlib.util.spec_from_file_location("swp_vm", "/srv/bzrg/teams/atsh/swp/vault/vault_manager.py")
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        return mod.get_secret("pub_a2a_gateway_token") or ""
    except Exception:
        return ""

def _send_battery_ask_v3(ch: str, now_sec: int):
    tok = _get_gw_token()
    if not tok:
        return
    try:
        payload = {
            "msg_id": f"bat_{ch}_{now_sec}",
            "conv": f"system:{ch}",
            "bot": "uac-bot",
            "agent": "uac/gatekeeper",
            "via": "battery_auditor",
            "kind": "request",
            "text": f"BATTERY_ASK channel={ch} ts={now_sec}",
            "required_capability": "sync_battery",
        }
        req = urllib.request.Request(
            "http://127.0.77.1:7060/sync_send",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=5).read()
    except Exception:
        pass

def trigger_battery_audit(target_channels=None) -> list:
    if not VAULT_P.exists():
        return []
    vd = json.loads(VAULT_P.read_text(encoding="utf-8"))
    chs = vd.get("channels", {})
    state = json.loads(AUDIT_STATE_P.read_text(encoding="utf-8")) if AUDIT_STATE_P.exists() else {}
    now_sec = int(time.time())
    hub_ok = _probe_hub()
    active_ch = get_active_channel()
    probed = []
    for ch, info in sorted(chs.items()):
        if target_channels and ch not in target_channels:
            continue
        is_conn = bool(info.get("connected", False))
        if not is_conn:
            continue
        prev = state.get(ch, {})
        if prev.get("status") == "pending":
            if now_sec - int(prev.get("requested_at", 0) or 0) < 21600:
                continue
            else:
                state.pop(ch, None)
                prev = {}
        if now_sec - int(prev.get("requested_at", 0) or 0) < 21600:
            continue
        should_ask = (target_channels is not None and ch in target_channels) or (ch == active_ch)
        if hub_ok and is_conn and should_ask:
            enqueue_to_muse(f"system:{ch}", 274004907, f"BATTERY_ASK channel={ch} ts={now_sec}")
            _send_battery_ask_v3(ch, now_sec)
            state[ch] = {"requested_at": now_sec, "status": "pending"}
            probed.append(ch)
        elif not hub_ok:
            state[ch] = {"requested_at": now_sec, "status": "hub_offline"}
    _atomic_json(AUDIT_STATE_P, state)
    return probed

if __name__ == "__main__":
    res = trigger_battery_audit()
    print("Probed channels:", ", ".join(res) if res else "none")
