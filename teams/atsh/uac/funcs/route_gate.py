import sqlite3
from .battery_op import check_and_reserve

DB = "/srv/bzrg/teams/atsh/history/uac_compiled.db"
RLM = "\u200f"

def _match_route(conn, target: str):
    row = conn.execute(
        "SELECT route_id, label, enabled, allowed_agents, fallback, risk, battery_cost FROM routes WHERE route_id=?",
        (target,),
    ).fetchone()
    if row:
        return row
    if target.startswith("codr0_"):
        return conn.execute(
            "SELECT route_id, label, enabled, allowed_agents, fallback, risk, battery_cost FROM routes WHERE route_id='codr0_exec'"
        ).fetchone()
    return None

def evaluate_traffic(agent: str, target: str) -> dict:
    short_ag = agent.strip().lower() if agent.strip().lower().startswith("mcpv") else "mcpv1"
    conn = sqlite3.connect(DB)
    row = _match_route(conn, target)
    conn.close()

    if not row:
        # مسیر ناشناخته: بررسی باتری و نیاز به تایید UAC
        bat = check_and_reserve(short_ag, 2.0, commit=False)
        return {
            "allowed": False,
            "reason": "unregistered_route",
            "message": f"مسیر '{target}' در UAC ثبت نشده است.",
            "battery": bat,
            "need_approval": True,
        }

    rid, label, enabled, allowed_agents, fallback, risk, cost = row
    allowed_set = {a.strip().lower() for a in allowed_agents.split(",") if a.strip()}
    agent_ok = ("*" in allowed_set) or (short_ag in allowed_set)

    if not enabled or not agent_ok:
        why = "مسیر توسط ادمین بسته شده است" if not enabled else f"ایجنت '{short_ag}' مجوز عبور از این مسیر را ندارد"
        fb_msg = f"مسیر جایگزین پیشنهادی: {fallback}" if fallback else "مسیر جایگزینی تعریف نشده است."
        return {
            "allowed": False,
            "reason": "route_closed",
            "route_id": rid,
            "label": label,
            "fallback": fallback,
            "message": f"⛔ {why} ({label}). {fb_msg}",
            "need_approval": False,
        }

    bat = check_and_reserve(short_ag, float(cost), commit=False)
    if not bat["enough"]:
        return {
            "allowed": False,
            "reason": "battery_empty",
            "route_id": rid,
            "label": label,
            "message": f"🪫 شارژ باتری '{short_ag}' تمام شده است (مانده: {bat['remaining']}، نیاز: {cost}).",
            "battery": bat,
            "need_approval": False,
        }

    if risk == "GREEN":
        after = check_and_reserve(short_ag, float(cost), commit=True)
        return {
            "allowed": True,
            "reason": "auto_pass",
            "route_id": rid,
            "label": label,
            "battery": after,
        }

    return {
        "allowed": False,
        "reason": "risk_approval_required",
        "route_id": rid,
        "label": label,
        "risk": risk,
        "cost": cost,
        "battery": bat,
        "message": f"⚠️ مسیر '{label}' نیازمند تایید UAC است (ریسک: {risk}).",
        "need_approval": True,
    }

def toggle_route(route_id: str, force_state: int = None) -> tuple[str, dict]:
    conn = sqlite3.connect(DB)
    if force_state is None:
        conn.execute("UPDATE routes SET enabled = CASE WHEN enabled=1 THEN 0 ELSE 1 END WHERE route_id=?", (route_id,))
    else:
        conn.execute("UPDATE routes SET enabled = ? WHERE route_id=?", (int(force_state), route_id))
    conn.commit()
    conn.close()
    return render_routes_panel()

def render_routes_panel() -> tuple[str, dict]:
    conn = sqlite3.connect(DB)
    rows = conn.execute("SELECT route_id, label, enabled, allowed_agents, fallback FROM routes ORDER BY route_id").fetchall()
    conn.close()

    lines = []
    buttons = []
    for rid, label, enabled, allowed_ag, fb in rows:
        icon = "🟢 باز" if enabled else "🔴 بسته"
        fb_txt = f" ↪️ <code>{fb}</code>" if fb else ""
        lines.append(f"• {icon} | <b>{label}</b> (مجاز: <code>{allowed_ag}</code>){fb_txt}")
        btn_icon = "🟢" if enabled else "🔴"
        buttons.append([{"text": f"{btn_icon} {label}", "callback_data": f"uac:rtoggle:{rid}"}])

    buttons.append([{"text": "🔄 بروزرسانی لیست", "callback_data": "uac:rlist"}])
    text = (
        f"{RLM}🛡️ <b>[UAC · کنترل مرکزی مسیرها و گلوگاه]</b>\n"
        f"{RLM}<i>برای باز یا بسته کردن فوری هر مسیر روی دکمه آن بزنید:</i>\n\n"
        + "\n".join(lines)
    )
    return text, {"inline_keyboard": buttons}


def select_backend(agent: str = "codr", preferred: str = "") -> dict:
    short_ag = agent.strip().lower() if agent.strip().lower().startswith("mcpv") else "mcpv1"
    conn = sqlite3.connect(DB)
    db_routes = [r[0] for r in conn.execute("SELECT route_id FROM routes WHERE enabled=1 ORDER BY route_id").fetchall()]
    candidates = []
    if preferred and preferred.strip():
        candidates.append(preferred.strip())
    for c in (["9router"] + [f"mcpv{i}" for i in range(1, 16)] + db_routes):
        if c not in candidates:
            candidates.append(c)
    visited = set()
    queue = list(candidates)
    while queue:
        rid = queue.pop(0)
        if not rid or rid in visited:
            continue
        visited.add(rid)
        row = _match_route(conn, rid)
        if not row:
            continue
        _, label, enabled, allowed_agents, fallback, risk, cost = row
        if fallback and fallback not in visited:
            queue.insert(0, fallback)
        if not enabled:
            continue
        allowed_set = {a.strip().lower() for a in allowed_agents.split(",") if a.strip()}
        if "*" not in allowed_set and short_ag not in allowed_set:
            continue
        if rid.startswith("mcpv"):
            bat = check_and_reserve(rid, float(cost), commit=False)
            if not bat.get("enough", True):
                continue
        conn.close()
        target_url = "http://127.0.77.1:7800/v1" if rid == "9router" else f"http://127.0.77.1:7101/mcp/v1?channel={rid}"
        return {
            "allowed": True,
            "selected": rid,
            "label": label,
            "url": target_url,
            "fallback": fallback or "",
        }
    conn.close()
    return {"allowed": False, "reason": "all_routes_disabled", "message": "تمام مسیرهای 9router و mcpv1/mcpv2 در UAC بسته یا فاقد شارژ هستند."}
