import json, subprocess, urllib.request

NULS_UNITS = {
    "gate": "bzrg-gate.service",
    "gate-ux": "bzrg-gate-ux.service",
    "nullclaw": "nullclaw.service",
    "nullhub": "nullhub.service",
}

def _uac_check(route: str):
    req = urllib.request.Request("http://127.0.77.1:7010/api/v1/gate", data=json.dumps({"agent": "gate", "channel": "mcpv1", "route": route, "cost": 0.5}).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try: return json.loads(urllib.request.urlopen(req, timeout=10).read().decode())
    except Exception as e: return {"allowed": False, "reason": str(e)}

def get_statuses():
    out = {}
    for k, unit in NULS_UNITS.items():
        r = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True)
        out[k] = r.stdout.strip() == "active"
    return out

def control_unit(key: str, action: str):
    if key not in NULS_UNITS or action not in ("start", "stop", "restart"):
        return "⚠️ دستور نامعتبر است."
    gate = _uac_check(f"exec_{action}_{key}")
    if not gate.get("allowed"):
        return f"🛡️ <b>UAC مسدود کرد:</b> {gate.get('reason')}"
    subprocess.run(["systemctl", action, NULS_UNITS[key]], check=False)
    return f"✅ عملیات <b>{action.upper()}</b> روی <code>{key}</code> انجام شد."

def get_recent_logs(key: str):
    unit = NULS_UNITS.get(key, "bzrg-gate.service")
    r = subprocess.run(["journalctl", "-u", unit, "-n", "8", "--no-pager", "-o", "cat"], capture_output=True, text=True)
    txt = (r.stdout or "لاگی یافت نشد.")[-2500:]
    return f"📝 <b>[لاگ زنده {key}]</b>\n<pre>{txt}</pre>"
