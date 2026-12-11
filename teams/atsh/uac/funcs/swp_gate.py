import json, urllib.request

def ask_uac_sync(target: str) -> dict:
    req = urllib.request.Request(
        "http://127.0.77.1:7010/api/v1/gate",
        data=json.dumps({"agent": "swp", "route": target, "cost": 0.2}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        return json.loads(urllib.request.urlopen(req, timeout=5).read().decode())
    except Exception as e:
        return {"allowed": False, "reason": str(e)}
