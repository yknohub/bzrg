import json, sqlite3, uuid
from datetime import datetime, timezone
from .check_policy import get_policy
from .battery_op import check_and_reserve
from .db import get_db

DB = "/srv/bzrg/teams/atsh/history/uac_compiled.db"
RLM = "\u200f"

def log_notification(category: str, agent: str, title: str, body: str, dav_insight: str = "", target: str = "-", status: str = "info", ref_id: str = "") -> str:
    nid = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    conn.execute(
        "INSERT INTO notifications (id, category, agent, target, title, body, dav_insight, status, ref_id, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (nid, category, agent, target, title, body, dav_insight, status, ref_id, now)
    )
    conn.commit()
    conn.close()
    return nid

def create_info_notification(body: dict, advise_fn=None) -> tuple[dict, str]:
    agent = str(body.get("agent", "system"))
    target = str(body.get("target", "general"))
    title = str(body.get("title", "گزارش و مشاوره سیستم"))
    detail = str(body.get("detail", "-"))
    kind = str(body.get("kind", "advisory"))  # advisory | report | error
    dav_note = str(body.get("dav_note", ""))
    if not dav_note and advise_fn:
        dav_info = advise_fn("GREEN", target, True)
        dav_note = dav_info.get("mitigation", "")

    nid = log_notification("info_report", agent, title, detail, dav_note, target=target, status=kind)
    if kind == "approval":
        text = (
            f"{RLM}🔐 <b>[UAC · درخواست مجوز #{nid}]</b>\n"
            f"{RLM}📌 <b>موضوع:</b> {title}\n"
            f"{RLM}🤖 <b>نماینده:</b> <code>{agent}</code> | 🎯 <b>بخش:</b> <code>{target}</code>\n"
            f"{RLM}📝 <b>شرح:</b> {detail}"
        )
        return {"id": nid, "category": "info_report", "kind": kind, "silent": False}, text
    if kind == "error":
        text = (
            f"{RLM}🚨 <b>[هشدار خطا #{nid}]</b>\n"
            f"{RLM}📌 <b>موضوع:</b> {title}\n"
            f"{RLM}🤖 <b>ایجنت:</b> <code>{agent}</code> | 🎯 <b>بخش:</b> <code>{target}</code>\n"
            f"{RLM}📝 <b>شرح:</b> {detail}"
        )
        return {"id": nid, "category": "info_report", "kind": kind, "silent": False}, text
    # Informational/Advisory: compact silent pointer only (full details live in Notif Center)
    text = f"{RLM}ℹ️ <b>[نوتیف خبری #{nid}]</b> {title} (<i>{agent}</i> — جزئیات در تاریخچه نوتیف‌ها)"
    return {"id": nid, "category": "info_report", "kind": kind, "silent": True}, text

def create_request(body: dict, advise_fn) -> tuple[dict, str | None, dict | None]:
    agent = str(body.get("agent", "unknown"))
    target = str(body.get("target", "general"))
    title = str(body.get("title", f"درخواست {target}"))
    detail = str(body.get("detail", "-"))

    conn = get_db()
    # جلوگیری از ارسال اسپم تکراری اگر درخواست مشابه هنوز pending است
    dup = conn.execute(
        "SELECT id, risk, battery_cost FROM decisions WHERE agent=? AND target=? AND status='pending' ORDER BY created_at DESC LIMIT 1",
        (agent, target)
    ).fetchone()
    if dup:
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("UPDATE decisions SET detail=?, updated_at=? WHERE id=?", (detail, now, dup["id"]))
        conn.commit()
        conn.close()
        return {"id": dup["id"], "status": "pending_dedup", "risk": dup["risk"], "battery_cost": dup["battery_cost"]}, None, None

    pol = get_policy(target)
    risk = str(body.get("risk") or pol["risk"]).upper()
    cost = float(body.get("battery_cost") or pol["battery_cost"])
    bat = check_and_reserve(agent, cost, commit=False)
    dav_info = advise_fn(risk, target, bat["enough"])

    req_id = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc).isoformat()
    dav_note = body.get("dav_note") or dav_info["mitigation"]
    if not bat["enough"]:
        dav_note = f"⚠️ کسری باتری ({bat['remaining']} از {cost})! " + dav_note

    conn.execute(
        "INSERT INTO decisions VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
        (req_id, agent, target, risk, cost, title, detail, dav_note, now, now),
    )
    conn.commit()
    conn.close()

    # ثبت در تاریخچه نوتیفیکیشن (دسته مجوزها)
    log_notification("approval", agent, title, detail, dav_note, target=target, status="pending", ref_id=req_id)

    badge = {"GREEN": "🟢 کم‌خطر", "YELLOW": "🟡 متوسط", "RED": "🔴 پرخطر"}.get(risk, "🟡 متوسط")
    text = (
        f"{RLM}🛡️ <b>[UAC · درخواست مجوز]</b>\n"
        f"{RLM}📌 <b>موضوع:</b> {title}\n"
        f"{RLM}🤖 <b>ایجنت:</b> <code>{agent}</code> | 🎯 <b>هدف:</b> <code>{target}</code>\n"
        f"{RLM}⚠️ <b>ریسک:</b> {badge} | 🔋 <b>باتری:</b> <code>{cost}</code> (مانده: <code>{bat['remaining']}</code>)\n"
        f"{RLM}📝 <b>جزئیات:</b> {detail}\n\n"
        f"{RLM}⚖️ <b>[پیش‌بینی DAV قبل از اجرا]:</b> {dav_note}"
    )
    kb = {
        "inline_keyboard": [
            [
                {"text": "✅ تایید اجرا", "callback_data": f"uac:approve:{req_id}"},
                {"text": "❌ رد درخواست", "callback_data": f"uac:reject:{req_id}"},
            ],
            [
                {"text": "⚖️ سوالات DAV", "callback_data": f"dav:probe:{req_id}"},
            ],
        ]
    }
    return {"id": req_id, "status": "pending", "risk": risk, "battery_cost": cost}, text, kb

def handle_callback(cb_data: str) -> str:
    _, action, req_id = cb_data.split(":", 2)
    conn = sqlite3.connect(DB)
    row = conn.execute("SELECT agent, target, risk, battery_cost, title, status FROM decisions WHERE id=?", (req_id,)).fetchone()
    if not row:
        conn.close()
        return f"{RLM}🛡️ <b>[UAC]</b> رکورد یافت نشد."
    agent, target, risk, cost, title, old_status = row
    if old_status != "pending":
        conn.close()
        return f"{RLM}🛡️ <b>[UAC]</b> این درخواست قبلاً تعیین تکلیف شده است ({old_status})."

    new_status = "approved" if action == "approve" else "rejected"
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("UPDATE decisions SET status=?, updated_at=? WHERE id=?", (new_status, now, req_id))
    conn.execute("UPDATE notifications SET status=? WHERE ref_id=?", (new_status, req_id))
    conn.commit()
    conn.close()

    bat_txt = ""
    if new_status == "approved":
        after = check_and_reserve(agent, float(cost), commit=True)
        bat_txt = f"\n{RLM}🔋 <b>شارژ باقیمانده {after['agent']}:</b> <code>{after['remaining']}</code>"
    icon = "✅ تایید شد" if new_status == "approved" else "❌ رد شد"
    log_notification("info_report", agent, f"نتیجه مجوز: {title}", f"وضعیت مجوز برای {target}: {icon}", target=target, status="report", ref_id=req_id)
    return f"{RLM}🛡️ <b>[UAC · نتیجه مجوز]</b>\n{RLM}📌 {title}\n{RLM}🤖 ایجنت: <code>{agent}</code> | وضعیت: <b>{icon}</b>{bat_txt}"
