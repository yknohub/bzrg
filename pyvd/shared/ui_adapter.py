import json
from pathlib import Path

BASE = Path("/srv/bzrg")

DEFAULT_AGENT_UIS = {
    "swp": {
        "agent": "swp",
        "bot_group": "uac",
        "icon": "📦",
        "label": "پنل سِپ (SWP)",
        "callback": "uac:swp:home",
        "commands": [
            {"cmd": "/swp_status", "desc": "وضعیت دیسک، ریپوها و آخرین بکاپ هفتگی"},
            {"cmd": "/swp_weekly", "desc": "اجرای دستی بکاپ هفتگی Markdown + SQL"},
            {"cmd": "/swp_restore", "desc": "راهنمای بازیابی انتخابی SQL یک هفته خاص"}
        ]
    },
    "dav": {
        "agent": "dav",
        "bot_group": "uac",
        "icon": "😈",
        "label": "مشاور ریسک (DAV)",
        "callback": "uac:dav:home",
        "commands": [
            {"cmd": "/dav_audit", "desc": "تحلیل ریسک و ممیزی شناسنامه سیستم"},
            {"cmd": "/dav_oracle", "desc": "بررسی پیش‌بینی‌های افق زمانی"}
        ]
    },
    "ment": {
        "agent": "ment",
        "bot_group": "uac",
        "icon": "🩺",
        "label": "پایشگر سلامت (Ment)",
        "callback": "uac:ment:home",
        "commands": [
            {"cmd": "/ment_health", "desc": "گزارش سلامت سرویس‌ها و منابع سرور"}
        ]
    },
    "codr": {
        "agent": "codr",
        "bot_group": "muss",
        "icon": "💻",
        "label": "توسعه‌دهنده (Codr)",
        "callback": "muss:codr:home",
        "commands": [
            {"cmd": "/cmd_codesearch", "desc": "جستجو در کدهای سیستم"},
            {"cmd": "/cmd_plan", "desc": "تبدیل هدف به چک‌لیست مرحله‌به‌مرحله"}
        ]
    },
    "dbugr": {
        "agent": "dbugr",
        "bot_group": "muss",
        "icon": "🛠️",
        "label": "دیباگر (dbugr)",
        "callback": "muss:dbugr:home",
        "commands": [
            {"cmd": "/cmd_dbugr", "desc": "حالت دیباگ محدود به پروژه"},
            {"cmd": "/cmd_dbghist", "desc": "تاریخچه فایل‌های تغییریافته"}
        ]
    }
}

def sync_agent_ui_manifests():
    """تضمین وجود فایل UI.json استاندارد در پوشه هر ایجنت تا هنگام جابه‌جایی منو خودکار بسازد"""
    search_dirs = [
        BASE / "agents/ops/swp",
        BASE / "services/dav",
        BASE / "muss/ment",
        BASE / "agents/muss/codr",
        BASE / "agents/muss/dbugr",
        BASE / "agents/intel/crawler",
    ]
    for d in search_dirs:
        if not d.exists():
            continue
        ui_file = d / "UI.json"
        if not ui_file.exists() and d.name in DEFAULT_AGENT_UIS:
            ui_file.write_text(json.dumps(DEFAULT_AGENT_UIS[d.name], ensure_ascii=False, indent=2), encoding="utf-8")

def build_dynamic_bot_menu(bot_group: str) -> list:
    """اسکن تمام UI.json های متعلق به یک ربات و ساخت خودکار ردیف‌های دکمه تلگرام"""
    sync_agent_ui_manifests()
    buttons = []
    for ui_file in BASE.rglob("UI.json"):
        if any(skip in ui_file.parts for skip in ("_archive_legacy", "sync", "staging")):
            continue
        try:
            data = json.loads(ui_file.read_text(encoding="utf-8"))
            if data.get("bot_group") == bot_group and data.get("label") and data.get("callback"):
                buttons.append({"text": f"{data.get('icon', '🔹')} {data['label']}", "callback_data": data["callback"]})
        except Exception:
            pass
    # چیدمان دو ستونی تمیز
    rows = [buttons[i:i+2] for i in range(0, len(buttons), 2)]
    return rows
