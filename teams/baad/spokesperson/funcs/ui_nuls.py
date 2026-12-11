from .monitor import NULS_UNITS, get_statuses
from .nuls_agents import AGENT_META, load_state

def view_dashboard():
    st = get_statuses()
    lines = ["⚡ <b>[Nuls · پنل مدیریت تیم]</b>\nوضعیت سرویس‌ها:\n"]
    for k, ok in st.items():
        lines.append(f"{'🟢' if ok else '🔴'} <b>{k}</b>")
    kb = {"inline_keyboard": [
        [{"text": "🤖 ایجنت‌ها و گفتگو", "callback_data": "nuls:menu:agents"},
         {"text": "🎛️ کنترل سرویس‌ها", "callback_data": "nuls:menu:ctrl"}],
        [{"text": "🔄", "callback_data": "nuls:menu:home"}],
    ]}
    return "\n".join(lines), kb

def view_controls():
    st = get_statuses()
    rows = []
    for k in NULS_UNITS:
        ok = st.get(k, False)
        rows.append([
            {"text": f"{'🟢' if ok else '🔴'} {k}", "callback_data": f"nuls:ag:{k if k in AGENT_META else 'gate'}"},
            {"text": "▶️", "callback_data": f"nuls:act:start:{k}"},
            {"text": "🔄", "callback_data": f"nuls:act:restart:{k}"},
            {"text": "⏹️", "callback_data": f"nuls:act:stop:{k}"},
            {"text": "📜", "callback_data": f"nuls:log:{k}"},
        ])
    rows.append([{"text": "🏠", "callback_data": "nuls:menu:home"}])
    return "🎛️ <b>[کنترل سریع و لاگ]</b>", {"inline_keyboard": rows}

def view_agents_list():
    cur = load_state().get("active_chat_agent")
    rows = [
        [{"text": "⚡ Gate", "callback_data": "nuls:ag:gate"}, {"text": "🕸️ Nexus", "callback_data": "nuls:ag:nexus"}],
        [{"text": "📊 Intel", "callback_data": "nuls:ag:intel"}, {"text": "🏗️ Infra", "callback_data": "nuls:ag:infra"}],
        [{"text": "🎨 Prism", "callback_data": "nuls:ag:prism"}, {"text": "🏠", "callback_data": "nuls:menu:home"}],
    ]
    note = f"\n💬 گفتگوی مستقیم فعلی: <b>{cur}</b>" if cur else ""
    return f"🤖 <b>[ایجنت‌های تیم Nuls]</b>\nبرای تنظیم، دیدن ابزارها یا گفتگوی مستقیم انتخاب کنید:{note}", {"inline_keyboard": rows}

def view_agent_page(ag: str):
    meta = AGENT_META.get(ag, AGENT_META["gate"])
    st = load_state()
    rules = st.get("rules", {}).get(ag, [])
    tools_str = " • ".join([f"<code>{t}</code>" for t in meta["tools"]])
    rules_str = "\n".join([f"  ▫️ {r}" for r in rules[-4:]]) or "  <i>قانونی ثبت نشده</i>"
    txt = (
        f"<b>{meta['title']}</b>\n\n"
        f"🧰 <b>ابزارها:</b> {tools_str}\n"
        f"🧠 <b>آموزش‌های ثبت‌شده:</b>\n{rules_str}\n\n"
        f"برای آموزش بنویس: <code>یاد بگیر {ag}: متن قانون</code>"
    )
    kb = {"inline_keyboard": [
        [{"text": f"💬 گفتگو مستقیم با {ag}", "callback_data": f"nuls:chat:{ag}"},
         {"text": "📜 لاگ", "callback_data": f"nuls:log:{ag if ag in NULS_UNITS else 'gate'}"}],
        [{"text": "⬅️", "callback_data": "nuls:menu:agents"}, {"text": "🏠", "callback_data": "nuls:menu:home"}],
    ]}
    return txt, kb
