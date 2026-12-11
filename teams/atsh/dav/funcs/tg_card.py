import sqlite3
from .advise import get_advice

UAC_DB = "/srv/bzrg/teams/atsh/history/uac_compiled.db"
RLM = "\u200f"

def handle_callback(cb_data: str) -> tuple[str, dict]:
    _, action, req_id = cb_data.split(":", 2)
    conn = sqlite3.connect(UAC_DB)
    row = conn.execute("SELECT agent, target, risk, title FROM decisions WHERE id=?", (req_id,)).fetchone()
    conn.close()
    if not row:
        return f"{RLM}⚖️ <b>[DAV]</b> پرونده یافت نشد.", {"inline_keyboard": []}
    agent, target, risk, title = row
    adv = get_advice(risk, target, True)
    q_lines = "\n".join(f"• {q}" for q in adv["questions"])
    text = (
        f"{RLM}⚖️ <b>[DAV · بررسی و مذاکره ریسک]</b>\n"
        f"{RLM}📌 <b>پرونده:</b> {title} (<code>{agent}</code>)\n\n"
        f"{RLM}❓ <b>سوالات کلیدی قبل از تایید:</b>\n<code>{q_lines}</code>\n\n"
        f"{RLM}💡 <b>پیشنهاد کاهش ریسک:</b>\n<code>{adv['mitigation']}</code>"
    )
    kb = {
        "inline_keyboard": [[
            {"text": "✅ پذیرش و تایید UAC", "callback_data": f"uac:approve:{req_id}"},
            {"text": "❌ رد درخواست", "callback_data": f"uac:reject:{req_id}"},
        ]]
    }
    return text, kb
