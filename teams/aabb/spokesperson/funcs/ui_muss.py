from .memory import load_mem

def view_home():
    m = load_mem()
    cur = m.get("active_chat_agent")
    note = f"\n💬 اتصال مستقیم فعلی: <b>{cur}</b>" if cur else ""
    txt = (
        f"🧠 <b>[Muss · پنل مدیریت تیم]</b>{note}\n"
        f"🎯 دیدگاه Scout: <code>{m.get('scout_mode','code')}</code> | 📚 حافظه: <b>{len(m.get('preferences',[]))}</b> قانون"
    )
    kb = {"inline_keyboard": [
        [{"text": "🤖 ایجنت‌ها و گفتگو", "callback_data": "muss:menu:agents"},
         {"text": "🔍 دیدگاه Scout", "callback_data": "muss:menu:scout"}],
        [{"text": "🩺 سلامت Ment", "callback_data": "muss:menu:ment"},
         {"text": "🧠 حافظه و قوانین", "callback_data": "muss:menu:mem"}],
        [{"text": "🔄", "callback_data": "muss:menu:home"}],
    ]}
    return txt, kb

def view_agents_list():
    kb = {"inline_keyboard": [
        [{"text": "🏗️ codr (معمار)", "callback_data": "muss:ag:codr"},
         {"text": "🔍 scout (محقق)", "callback_data": "muss:ag:scout"}],
        [{"text": "🩺 ment (ناظر)", "callback_data": "muss:ag:ment"},
         {"text": "🏠", "callback_data": "muss:menu:home"}],
    ]}
    return "🤖 <b>[ایجنت‌های تیم Muss]</b>\nبرای دیدن ابزارها، آموزش یا گفتگوی مستقیم انتخاب کنید:", kb

def view_agent_page(ag: str):
    meta = {
        "codr": ("🏗️ codr (معمار و کدنویس)", ["wizard_idea", "code_gen", "stack_compare"]),
        "scout": ("🔍 scout (کرالر و جستجوگر)", ["github_search", "web_crawl", "mcp_directory"]),
        "ment": ("🩺 ment (ممیز سلامت)", ["audit_health", "registry_check"]),
    }.get(ag, ("codr", []))
    prefs = [p["rule"] for p in load_mem().get("preferences", [])[-4:]]
    p_str = "\n".join([f"  ▫️ {r}" for r in prefs]) or "  <i>قانونی ثبت نشده</i>"
    txt = (
        f"<b>{meta[0]}</b>\n\n"
        f"🧰 <b>ابزارها:</b> {' • '.join([f'<code>{t}</code>' for t in meta[1]])}\n"
        f"🧠 <b>قوانین حافظه:</b>\n{p_str}\n\n"
        f"برای آموزش بنویس: <code>یاد بگیر: متن قانون</code>"
    )
    kb = {"inline_keyboard": [
        [{"text": f"💬 گفتگو مستقیم با {ag}", "callback_data": f"muss:chat:{ag}"}],
        [{"text": "⬅️", "callback_data": "muss:menu:agents"}, {"text": "🏠", "callback_data": "muss:menu:home"}],
    ]}
    return txt, kb

def view_scout_modes():
    cur = load_mem().get("scout_mode", "code")
    kb = {"inline_keyboard": [
        [{"text": "💻 کدنویسی", "callback_data": "muss:mode:code"},
         {"text": "📚 پژوهشی", "callback_data": "muss:mode:research"},
         {"text": "📰 خبری", "callback_data": "muss:mode:news"}],
        [{"text": "🏠", "callback_data": "muss:menu:home"}],
    ]}
    return f"🔍 <b>[دیدگاه وب‌گردی Scout]</b>\nحالت فعلی: <b>{cur}</b>", kb

def view_memory():
    prefs = load_mem().get("preferences", [])
    lines = ["🧠 <b>[حافظه بلندمدت Muss]</b>\n"] + ([f"• <code>{p['ts']}</code>: {p['rule']}" for p in prefs[-6:]] or ["<i>خالی</i>"])
    return "\n".join(lines), {"inline_keyboard": [[{"text": "🏠", "callback_data": "muss:menu:home"}]]}
