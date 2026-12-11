import json
from pathlib import Path

STATE_FILE = Path("/srv/bzrg/teams/baad/spokesperson/agents_memory.json")

AGENT_META = {
    "gate": {"title": "⚡ Gate (دروازه اجرایی)", "tools": ["nullclaw_exec", "channel_router", "uac_gate"]},
    "nexus": {"title": "🕸️ Nexus (هماهنگ‌کننده تسک)", "tools": ["task_planner", "queue_dispatch"]},
    "intel": {"title": "📊 Intel (تحلیلگر داده)", "tools": ["log_analyzer", "metrics_read"]},
    "infra": {"title": "🏗️ Infra (زیرساخت و سرویس)", "tools": ["systemd_ctl", "nginx_check"]},
    "prism": {"title": "🎨 Prism (ویژوال و گزارش)", "tools": ["chart_render", "summary_card"]},
}

def load_state():
    if STATE_FILE.exists():
        try: return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception: pass
    return {"active_chat_agent": None, "rules": {}, "history": []}

def save_state(st):
    STATE_FILE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")

def teach_agent(ag: str, rule: str):
    st = load_state()
    st.setdefault("rules", {}).setdefault(ag, []).append(rule.strip())
    save_state(st)
