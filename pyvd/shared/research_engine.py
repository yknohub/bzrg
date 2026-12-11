import json, urllib.request
from datetime import datetime, timezone
from pathlib import Path

STATE_FILE = Path("/srv/bzrg/teams/atsh/uac/compiled/research_sessions.json")
R9_URL = "http://127.0.77.1:7800/v1/chat/completions"

def _r9_key() -> str:
    ep = Path("/srv/bzrg/teams/atsh/uac/.env")
    if ep.exists():
        for l in ep.read_text(encoding="utf-8").splitlines():
            if l.startswith("R9_API_KEY="):
                return l.split("=", 1)[1].strip()
    return ""

def _load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"projects": {}, "active_project": None}

def _save_state(st: dict):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")

def _consult_second_model(topic: str, question: str) -> str:
    payload = {
        "model": "reason",
        "messages": [
            {"role": "system", "content": "تو مشاور ارشد علمی و روش‌شناسی پژوهش هستی. پاسخ دقیق، نقادانه و ساختاریافته به فارسی بده."},
            {"role": "user", "content": f"موضوع پژوهش: {topic}\nسوال مشاوره‌ای: {question}"}
        ],
        "max_tokens": 700,
        "stream": False
    }
    req = urllib.request.Request(
        R9_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "CCIL-Core/2.0", "Authorization": f"Bearer {_r9_key()}"},
        method="POST"
    )
    try:
        raw = urllib.request.urlopen(req, timeout=25).read().decode("utf-8").strip()
        obj, _ = json.JSONDecoder().raw_decode(raw)
        return ((obj.get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
    except Exception as e:
        return f"(خطا در اتصال به مدل مشاور دوم: {e})"

def run_shekaft(args: dict) -> str:
    """
    ابزار شکافت (Dissection & Iterative Branching):
    mode:
      - 'analyze': شناسایی موضوعات چسبیده در متن/مقاله و پیشنهاد نقاط گسست برای مشورت با کاربر
      - 'commit': ثبت شاخه‌های تاییدشده کاربر در درخت پژوهش
      - 'consult': گرفتن مشاوره از مدل دوم در پایپ‌لاین + تولید پرامپت آماده برای هوش مصنوعی بیرونی
    """
    mode = str(args.get("mode", "analyze"))
    proj = str(args.get("project_id") or "default_research")
    st = _load_state()
    p_data = st["projects"].setdefault(proj, {"branches": {}, "levels": {}, "notes": [], "updated_at": ""})
    st["active_project"] = proj

    if mode == "commit":
        branches = args.get("branches") or []
        for idx, b in enumerate(branches, 1):
            bid = f"B{len(p_data['branches']) + idx}"
            p_data["branches"][bid] = {"title": str(b), "status": "dissected", "level": 0}
        p_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        _save_state(st)
        return json.dumps({
            "ok": True,
            "project": proj,
            "saved_branches": p_data["branches"],
            "next_hint": "شاخه‌ها ثبت شدند. اکنون کاربر می‌تواند هر شاخه را برای «شکافت عمیق‌تر» یا «بافت (آموزش سطح‌بندی‌شده)» انتخاب کند."
        }, ensure_ascii=False)

    if mode == "consult":
        topic = str(args.get("topic", proj))
        q = str(args.get("question", "بهترین نقاط گسست و روش‌شناسی این مبحث چیست؟"))
        internal_opinion = _consult_second_model(topic, q)
        external_prompt = (
            f"در حال تحلیل و شکافت علمی مبحث «{topic}» هستم.\n"
            f"سوال کلیدی: {q}\n"
            "لطفاً: ۱) موضوعات اصلی درهم‌تنیده را تفکیک کن، ۲) بهترین نقاط شکافت مفهومی را پیشنهاد بده، و ۳) پیش‌نیازهای هر شاخه را به ترتیب از پایه تا مرز دانش روز مشخص کن."
        )
        p_data["notes"].append({"ts": datetime.now(timezone.utc).isoformat(), "type": "consult", "q": q, "opinion": internal_opinion[:500]})
        _save_state(st)
        return json.dumps({
            "ok": True,
            "pipeline_second_opinion": internal_opinion,
            "external_ai_prompt_for_user": external_prompt
        }, ensure_ascii=False)

    # حالت پیش‌فرض: analyze
    raw_text = str(args.get("content", ""))[:4000]
    p_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save_state(st)
    return json.dumps({
        "ok": True,
        "instruction_to_agent": (
            "متن/مقاله زیر را با رویکرد «شکافت علمی» بررسی کن: "
            "۱) نشان بده این متن چند موضوع مختلف را به هم چسبانده است. "
            "۲) ۲ تا ۴ نقطه گسست (Break-point) پیشنهادی ارائه بده و از کاربر بپرس کدام نقطه شکافت را ترجیح می‌دهد. "
            "۳) بپرس آیا مایل است از ابزار مشاوره (consult) برای گرفتن نظر مدل دوم یا پرامپت بیرونی استفاده شود یا مستقیم یکی از شاخه‌ها را وارد مرحله «بافت» کنیم."
        ),
        "content_excerpt": raw_text,
        "existing_branches": p_data["branches"]
    }, ensure_ascii=False)

def run_baft(args: dict) -> str:
    """
    ابزار بافت (Step-by-step Synthesis, Grilling & Adaptive Leveling):
    mode:
      - 'grill': طرح سوالات تشخیصی برای سنجش دانش فعلی کاربر
      - 'teach': آموزش پله‌به‌پله متناسب با سطح انتخاب‌شده (1=کودک 5 ساله تا 5=مرز علم روز)
      - 'set_level': تنظیم سطح یا توقف/پرش به شاخه دیگر
    """
    mode = str(args.get("mode", "grill"))
    proj = str(args.get("project_id") or "default_research")
    topic = str(args.get("topic", "مبحث انتخابی"))
    level = int(args.get("level", 1))
    st = _load_state()
    p_data = st["projects"].setdefault(proj, {"branches": {}, "levels": {}, "notes": [], "updated_at": ""})
    p_data["levels"][topic] = level
    p_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save_state(st)

    level_desc = {
        1: "سطح ۱ (شهودی و ساده — قابل فهم برای کودک ۵ ساله، بدون فرمول و اصطلاح سنگین)",
        2: "سطح ۲ (مفاهیم پایه و سازوکار اصلی به زبان روشن)",
        3: "سطح ۳ (معماری فنی، روابط اجزا و کاربردهای عملی)",
        4: "سطح ۴ (جزئیات تخصصی، چالش‌ها و نقدهای علمی)",
        5: "سطح ۵ (مرز علم روز، مقالات جدید و اطلاعات تکمیلی پیشرفته)"
    }.get(max(1, min(5, level)), "سطح ۱")

    return json.dumps({
        "ok": True,
        "mode": mode,
        "topic": topic,
        "current_level": level,
        "level_guide": level_desc,
        "instruction_to_agent": (
            f"اکنون در حالت «بافت» ({mode}) روی مبحث «{topic}» در {level_desc} هستی. "
            "اگر mode='grill' است: ۲ یا ۳ سوال کوتاه و هوشمندانه بپرس تا بفهمی کاربر چه بخش‌هایی را بلد است تا از آن‌ها بپری و سطح دقیقش را تعیین کنی. "
            "اگر mode='teach' است: فقط یک پله مشخص از این سطح را شفاف و منسجم یاد بده، در پایان بپرس آیا همین‌جا کافی است، سطح بالاتر برود، یا بخشی از آن نیاز به «شکافت» دارد."
        )
    }, ensure_ascii=False)
