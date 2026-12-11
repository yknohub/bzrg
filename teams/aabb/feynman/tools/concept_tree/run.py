import json, urllib.request
from pathlib import Path

def _call_9router(prompt: str, max_tokens: int = 1200) -> str:
    key = ""
    ep = Path("/srv/bzrg/teams/atsh/uac/.env")
    if ep.exists():
        for l in ep.read_text(encoding="utf-8").splitlines():
            if l.startswith("R9_API_KEY="):
                key = l.split("=", 1)[1].strip()
    if not key:
        return "ERROR: R9_API_KEY missing"
    body = json.dumps({
        "model": "ccil-governed",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.3,
    }).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.77.1:7800/v1/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as r:
        data = json.loads(r.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"]

def execute(params: dict) -> dict:
    raw_sf = str(params.get("sections_file", "")).strip()
    if not raw_sf or raw_sf == ".":
        return {"ok": False, "error": "sections_file_not_specified"}
    sf = Path(raw_sf)
    if not sf.exists() or not sf.is_file():
        return {"ok": False, "error": "sections_file_not_found"}
    try:
        secs = json.loads(sf.read_text(encoding="utf-8"))
    except Exception as _je:
        return {"ok": False, "error": f"invalid_sections_json: {_je}"}
    snippet = "\n\n".join([
        "HEADINGS: " + ", ".join(secs.keys()),
        "ABSTRACT:\n" + secs.get("Abstract", secs.get("Preamble", ""))[:2500],
        "INTRO:\n" + secs.get("Introduction", "")[:3500],
    ])
    prompt = (
        "به فارسی، بر اساس چکیده و مقدمه این مقاله، یک درخت مفاهیم پیش‌نیاز بساز. "
        "موضوعات پایه و مستقل را به ترتیب یادگیری (از ساده به پیشرفته) شماره‌گذاری کن و بگو هر کدام برای فهم کدام بخش مقاله لازم است:\n\n"
        + snippet
    )
    try:
        ans = _call_9router(prompt, max_tokens=1000)
        return {"ok": True, "concept_tree": ans}
    except Exception as e:
        return {"ok": False, "error": f"llm_timeout_or_error: {e}"}
