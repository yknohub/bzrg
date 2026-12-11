import json, sys, urllib.request
from pathlib import Path

def _call_9router(prompt: str, max_tokens: int = 1200) -> str:
    if "/srv/bzrg/pyvd" not in sys.path:
        sys.path.insert(0, "/srv/bzrg/pyvd")
    from shared.llm_client import chat_completion
    res = chat_completion("feynman", [{"role": "user", "content": prompt}], temperature=0.3, models=["openrouter/cohere/north-mini-code:free", "fast"], timeout=25)
    if not res.get("ok"):
        raise RuntimeError(res.get("error", "llm_error"))
    return str(res.get("reply") or "")

def execute(params: dict) -> dict:
    sec_name = str(params.get("section", "Methods")).strip()
    text = str(params.get("text", "")).strip()
    avail_keys = []
    if not text and params.get("sections_file"):
        sf = Path(str(params["sections_file"]))
        if not sf.exists():
            return {"ok": False, "error": "sections_file_not_found"}
        secs = json.loads(sf.read_text(encoding="utf-8"))
        sec_map = {}
        if isinstance(secs, dict) and isinstance(secs.get("chunks"), list):
            for ch in secs["chunks"]:
                if isinstance(ch, dict):
                    k = str(ch.get("section") or ch.get("title") or "").strip()
                    v = str(ch.get("text") or ch.get("content") or "").strip()
                    if k and v:
                        sec_map[k] = (sec_map.get(k, "") + "\n" + v).strip()
        elif isinstance(secs, list):
            for ch in secs:
                if isinstance(ch, dict):
                    k = str(ch.get("section") or ch.get("title") or "").strip()
                    v = str(ch.get("text") or ch.get("content") or "").strip()
                    if k and v:
                        sec_map[k] = (sec_map.get(k, "") + "\n" + v).strip()
        elif isinstance(secs, dict):
            sec_map = {str(k): str(v) for k, v in secs.items() if v}
        avail_keys = list(sec_map.keys())
        text = sec_map.get(sec_name, "")
        if not text:
            for k, v in sec_map.items():
                if k.lower() == sec_name.lower():
                    text = v
                    break
        if not text and sec_name.lower() in ("approach", "methodology", "methods", "method", "materials"):
            for alt in ("Approach", "Methodology", "Methods", "Method", "Materials"):
                for k, v in sec_map.items():
                    if alt.lower() in k.lower() and v:
                        text = v
                        break
                if text:
                    break
    if not text:
        return {"ok": False, "error": f"section_empty_or_missing: {sec_name}", "available_keys": avail_keys}

    prompt = (
        f"این بخش از مقاله ({sec_name}) را دقیقاً در ۳ لایه به فارسی توضیح بده:\n"
        "۱) **توضیح غیرفرمولی (تکنیک فاینمن / برای مبتدی):** شهود اصلی را با یک مثال ملموس و روزمره بگو.\n"
        "۲) **کالبدشکافی فرمولی (گام‌به‌گام):** تک‌تک فرمول‌ها و نمادهای داخل متن را معنی کن، منطق ریاضی‌اش را بگو و با یک مثال عددی کوچک و واقعی حلش کن.\n"
        "۳) **متن روایی برای پادکست:** یک متن روان و شنیداری (بدون نماد ریاضی خام) آمادهٔ تبدیل به پادکست بنویس.\n\n"
        + text[:1200]
    )
    try:
        ans = _call_9router(prompt, max_tokens=1200)
        return {"ok": True, "section": sec_name, "explanation": ans}
    except Exception as e:
        return {"ok": False, "error": f"llm_timeout_or_error: {e}"}
