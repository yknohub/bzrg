import html
from .tg_client import ADMIN_ID, tg_call

def send_jit_card(state: int, actor: str, perm: str, target: str, req_id: str):
    if not ADMIN_ID: return
    lbl = "🟡 یادگیری" if state == 3 else "🔵 تایید"
    kb = {"inline_keyboard": [[
        {"text": "✅ همین بار", "callback_data": f"uac:jit:once:{actor}:{perm}:{req_id}"},
        {"text": "🟢 همیشه", "callback_data": f"uac:jit:always:{actor}:{perm}:{req_id}"},
        {"text": "❌ رد", "callback_data": f"uac:jit:deny:{actor}:{perm}:{req_id}"},
    ]]}
    tg_call("sendMessage", {"chat_id": ADMIN_ID, "text": f"{lbl} <b>[UAC · درخواست مجوز]</b>\n🤖 <b>{actor}</b> | 🔑 <code>{perm}</code>\n🎯 <code>{html.escape(str(target))}</code>", "parse_mode": "HTML", "reply_markup": kb})
