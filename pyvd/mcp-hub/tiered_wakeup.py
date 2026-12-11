#!/usr/bin/env python3
import importlib.util, json, os, sys, time, urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/teams/atsh/uac")
sys.path.insert(0, "/srv/bzrg/pyvd")
from funcs.battery_tehran import get_active_channel
from shared.brain import enqueue_to_muse

STATE_P = Path("/srv/bzrg/teams/atsh/history/tiered_wakeup_state.json")
INBOX_P = Path("/srv/bzrg/muss/agents/codr0/queue/inbox.jsonl")

def _atomic_write(p: Path, data: dict):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, p)

def get_last_user_msg_ts() -> float:
    if not INBOX_P.exists():
        return 0.0
    last_ts = 0.0
    for line in INBOX_P.read_text(encoding="utf-8", errors="ignore").splitlines()[-50:]:
        try:
            obj = json.loads(line)
            if str(obj.get("source", "")).startswith("system:"):
                continue
            ts_str = obj.get("_received_at") or obj.get("ts") or obj.get("created_at")
            if ts_str:
                t = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00")).timestamp()
                if t > last_ts:
                    last_ts = t
        except Exception:
            pass
    return last_ts

def main():
    active_ch = get_active_channel()
    now = time.time()
    st = json.loads(STATE_P.read_text(encoding="utf-8")) if STATE_P.exists() else {}
    last_msg = max(get_last_user_msg_ts(), float(st.get("last_pulse_ts", 0.0)))
    if last_msg <= 0:
        try:
            _sp = importlib.util.spec_from_file_location("swp_vm", "/srv/bzrg/teams/atsh/swp/vault/vault_manager.py")
            _vm = importlib.util.module_from_spec(_sp)
            _sp.loader.exec_module(_vm)
            _tok = _vm.get_secret("pub_a2a_gateway_token") or ""
            if _tok:
                _wreq = urllib.request.Request(
                    "http://127.0.77.1:7060/sync_send",
                    data=json.dumps({"msg_id": f"wakeup_{active_ch}_{int(now)}", "conv": f"system:{active_ch}", "agent": "uac/gatekeeper", "via": "tiered_wakeup", "kind": "control", "ctl": "wakeup", "channel": active_ch}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {_tok}"},
                    method="POST",
                )
                urllib.request.urlopen(_wreq, timeout=5).read()
        except Exception:
            pass
        st["last_pulse_ts"] = now
        _atomic_write(STATE_P, st)
        return

    try:
        from funcs.battery_tehran import get_channel_step, get_active_shift, load_channel_manifest
        from funcs.notif_ledger import log_notification
        if get_channel_step(active_ch) == 3:
            act_ms = int(load_channel_manifest(active_ch).get("last_poll_ms", 0) or 0)
            fresher = [c for c in get_active_shift() if c != active_ch and int(load_channel_manifest(c).get("last_poll_ms", 0) or 0) > act_ms and get_channel_step(c) in (1, 2)]
            if fresher and (now - float(st.get("last_shift_notif_ts", 0.0))) >= 3600:
                log_notification("tiered-wakeup", f"کانال {active_ch} ساکت است (پله ۳)", f"کانال‌های فعال‌تر در شیفت: {', '.join(fresher)}. برای تغییر کانال از پنل باتری تأیید کنید.", urgency="normal", dav_note="shift")
                st["last_shift_notif_ts"] = now
                _atomic_write(STATE_P, st)
    except Exception:
        pass

    idle_min = (now - last_msg) / 60.0
    if idle_min >= 140:
        enqueue_to_muse(
            f"system:{active_ch}",
            274004907,
            f"[WAKEUP_PULSE:{active_ch}] سیگنال حفظ آمادگی شیفت روزانه ({active_ch}) — بازگشت به پله ۱."
        )
        try:
            _sp = importlib.util.spec_from_file_location("swp_vm", "/srv/bzrg/teams/atsh/swp/vault/vault_manager.py")
            _vm = importlib.util.module_from_spec(_sp)
            _sp.loader.exec_module(_vm)
            _tok = _vm.get_secret("pub_a2a_gateway_token") or ""
            if _tok:
                _wreq = urllib.request.Request(
                    "http://127.0.77.1:7060/sync_send",
                    data=json.dumps({"msg_id": f"wakeup_{active_ch}_{int(now)}", "conv": f"system:{active_ch}", "agent": "uac/gatekeeper", "via": "tiered_wakeup", "kind": "control", "ctl": "wakeup", "channel": active_ch}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {_tok}"},
                    method="POST",
                )
                urllib.request.urlopen(_wreq, timeout=5).read()
        except Exception:
            pass
        st["last_pulse_ts"] = now
        st["last_channel"] = active_ch
        _atomic_write(STATE_P, st)
        print(f"Wakeup pulse sent for {active_ch} at idle={idle_min:.1f}m")

if __name__ == "__main__":
    main()
