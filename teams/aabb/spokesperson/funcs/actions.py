import json, urllib.request
from pathlib import Path
from .memory import load_mem

def _post(url: str, payload: dict, timeout=15):
    req = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    try: return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8"))
    except Exception as e: return {"ok": False, "error": str(e)}

def check_uac(agent: str, route: str):
    return _post("http://127.0.77.1:7010/api/v1/gate", {"agent": agent, "route": route, "cost": 0.5})

def run_scout(query: str):
    gate = check_uac("scout", "web_search")
    if not gate.get("allowed"):
        return f"🛡️ <b>UAC مسدود کرد:</b> {gate.get('reason')}"
    mem = load_mem()
    mode = mem.get("scout_mode", "code")
    prefs = [p["rule"] for p in mem.get("preferences", [])[-3:]]
    res = _post("http://127.0.77.1:7102/research", {"title": query, "keywords": f"{query} ({mode})", "must_haves": prefs}, timeout=20)
    items = (res.get("report") or {}).get("github_matches", [])[:4]
    if not items:
        return f"🔍 <b>[Scout · مود {mode}]</b> نتیجه‌ای یافت نشد."
    lines = [f"🔍 <b>[Scout · جستجو با دیدگاه {mode}]</b>\n"]
    for i, x in enumerate(items, 1):
        if "name" in x:
            lines.append(f"{i}. <a href='{x.get('url','#')}'>{x.get('name','-')}</a> ⭐ {x.get('stars',0)} ({x.get('language','-')})\n   <i>{(x.get('description') or '')[:90]}</i>")
    return "\n".join(lines)

def get_ment_status():
    rep = Path("/srv/bzrg/teams/aabb/daily/ment_reports/latest.json")
    if rep.exists():
        try:
            d = json.loads(rep.read_text(encoding="utf-8"))
        except Exception:
            return "🩺 <b>[Ment]</b> فایل گزارش خواندنی نیست."
        return f"🩺 <b>[Ment · گزارش سلامت]</b>\nوضعیت: <b>{d.get('status','OK')}</b>\nزمان: <code>{d.get('timestamp','-')}</code>"
    return "🩺 <b>[Ment]</b> هنوز گزارشی ثبت نشده است."
