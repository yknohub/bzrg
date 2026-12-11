import json as _pjson
from pathlib import Path as _PPath
_POL_PATH = _PPath("/srv/bzrg/teams/atsh/uac/raw/policies.json")
_TOOL_OWNER_MAP = {
    "doi_lookup": "intel/paperbot/doi_lookup",
    "paper_fetch": "intel/paperbot/paper_fetch",
    "paper_chunk": "intel/paperbot/paper_chunk",
    "paper_podcast": "intel/paperbot/paper_podcast",
    "web_extract": "intel/crawler/web_extract",
    "gh_search": "intel/crawler/gh_search",
    "link_mapper": "intel/crawler/link_mapper",
    "code_search": "muss/codr/code_search",
    "quick_audit": "muss/dbugr/quick_audit",
}
_POL_CACHE = {"mtime": 0.0, "rules": {}}

def _load_policies() -> dict:
    if not _POL_PATH.exists():
        return {}
    try:
        return _pjson.loads(_POL_PATH.read_text(encoding="utf-8")).get("rules", {})
    except Exception:
        return {}

def _load_policies_cached() -> dict:
    if not _POL_PATH.exists():
        return {}
    mt = _POL_PATH.stat().st_mtime
    if mt == _POL_CACHE["mtime"] and _POL_CACHE["rules"]:
        return _POL_CACHE["rules"]
    rules = _load_policies()
    _POL_CACHE["mtime"] = mt
    _POL_CACHE["rules"] = rules
    return rules

def _get_policy_rule(target: str) -> dict | None:
    try:
        if not _POL_PATH.exists():
            return None
        rules = _load_policies_cached()
        t_clean = target[5:] if target.startswith("tool:") else target
        short = t_clean.split("/")[-1]
        mapped = _TOOL_OWNER_MAP.get(short, "")
        candidates = [target, t_clean, short, f"intel/{t_clean}", f"intel/paperbot/{short}", mapped]
        if mapped:
            candidates.append("/".join(mapped.split("/")[1:]))
        for k in candidates:
            if k and isinstance(rules.get(k), dict):
                return rules[k]
    except Exception:
        pass
    return None

def _check_policy_green(target: str) -> bool:
    try:
        if not _POL_PATH.exists():
            return False
        rules = _load_policies_cached()
        t_clean = target[5:] if target.startswith("tool:") else target
        short = t_clean.split("/")[-1]
        mapped = _TOOL_OWNER_MAP.get(short, "")
        candidates = [target, t_clean, short, f"intel/{t_clean}", f"intel/paperbot/{short}", mapped]
        if mapped:
            candidates.append("/".join(mapped.split("/")[1:]))
        for k in candidates:
            if not k:
                continue
            r = rules.get(k)
            if isinstance(r, dict) and r.get("risk") == "GREEN" and r.get("action") == "auto_allow":
                return True
    except Exception:
        pass
    return False

from datetime import datetime, timedelta, timezone
from .db import AGENTS, get_db
from .jit_notify import send_jit_card
from .tg_client import ADMIN_ID, tg_call

def send_red_alert(actor: str, perm: str, target: str):
    if not ADMIN_ID:
        return
    kb = {"inline_keyboard": [
        [
            {"text": "🔵 پرسیدن", "callback_data": f"uac:upg:{actor}:{perm}:2"},
            {"text": "🟡 یادگیری", "callback_data": f"uac:upg:{actor}:{perm}:3"},
            {"text": "🟢 مجاز", "callback_data": f"uac:upg:{actor}:{perm}:1"},
        ],
        [{"text": "🔇 نادیده بگیر", "callback_data": "uac:noop"}]
    ]}
    txt = (
        f"🛑 <b>[UAC · هشدار خط قرمز]</b>\n"
        f"🤖 <b>ایجنت:</b> <code>{actor}</code> | 🔑 <b>دسترسی:</b> <code>{perm}</code>\n"
        f"🎯 <b>هدف مسدودشده:</b> <code>{target}</code>\n\n"
        f"<i>این عملیات روی وضعیت 🔴 خط قرمز است و متوقف شد. برای تغییر سطح دسترسی انتخاب کنید:</i>"
    )
    tg_call("sendMessage", {"chat_id": ADMIN_ID, "text": txt, "parse_mode": "HTML", "reply_markup": kb})

def evaluate_request(body: dict):
    raw = str(body.get("agent", "codr")).strip().lower()
    ch = str(body.get("channel", "")).strip().lower()
    actor = raw if raw.startswith("mcpv") else (raw if raw in AGENTS else "codr")
    channel = raw if raw.startswith("mcpv") else (ch if ch.startswith("mcpv") else "mcpv1")
    target = str(body.get("route") or body.get("tool") or body.get("target") or "read").lower()
    if any(k in target for k in ("register_file", "github_push", "gdrive_upload", "add_account", "write", "save")):
        perm = "write"
    elif any(k in target for k in ("list_ledger", "list_accounts", "code_search", "read_file", "doi_lookup", "paper_chunk")):
        perm = "read"
    elif any(k in target for k in ("web_extract", "gh_search", "link_mapper", "web", "fetch", "crawl", "scout")):
        perm = "web"
    elif any(k in target for k in ("sync_now", "exec", "dispatch", "restart", "nullclaw")):
        perm = "exec"
    elif any(k in target for k in ("telegram", "send")):
        perm = "telegram"
    else:
        perm = "read"
    if actor == "uac":
        try:
            _c = get_db()
            _c.execute("INSERT INTO gate_logs (ts, actor, channel, perm, target, decision, reason) VALUES (?, 'uac', ?, ?, ?, 'ALLOWED', 'uac_bypass_logged')", (datetime.now(timezone.utc).isoformat(), channel, perm, target))
            _c.commit(); _c.close()
        except Exception:
            pass
        return {"allowed": True, "actor": "uac", "channel": channel, "perm": perm}

    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    conn = get_db()
    p_row = conn.execute("SELECT state FROM agent_perms WHERE agent=? AND perm=?", (actor, perm)).fetchone()
    if p_row is None and actor.startswith("mcpv"):
        p_row = conn.execute("SELECT state FROM agent_perms WHERE agent='codr' AND perm=?", (perm,)).fetchone()
    state = p_row["state"] if p_row else 0
    if state == 0:
        cutoff = (now - timedelta(seconds=60)).isoformat()
        recent = conn.execute("SELECT 1 FROM gate_logs WHERE actor=? AND perm=? AND decision='DENIED' AND ts > ?", (actor, perm, cutoff)).fetchone()
        conn.execute("INSERT INTO gate_logs (ts, actor, channel, perm, target, decision, reason) VALUES (?, ?, ?, ?, ?, 'DENIED', 'خط قرمز')", (now_iso, actor, channel, perm, target))
        conn.commit(); conn.close()
        if not recent:
            send_red_alert(actor, perm, target)
        return {"allowed": False, "reason": f"دسترسی '{perm}' برای '{actor}' روی خط قرمز است (هشدار به ادمین ارسال شد)."}

    app_id = str(body.get("approval_id") or "").strip()
    approved_ok = False
    if app_id.startswith("jit_"):
        jit_row = conn.execute("SELECT id FROM gate_logs WHERE actor=? AND perm=? AND target=? AND decision='JIT_GRANTED' AND reason=?", (actor, perm, target, app_id)).fetchone()
        if jit_row:
            approved_ok = True
            conn.execute("UPDATE gate_logs SET decision='JIT_USED' WHERE id=?", (jit_row["id"],))
    elif app_id:
        dec_row = conn.execute("SELECT 1 FROM decisions WHERE id=? AND agent=? AND target=? AND status='approved'", (app_id, actor, target)).fetchone()
        if dec_row:
            approved_ok = True

    if state == 1:
        conn.execute("UPDATE agent_perms SET last_used=? WHERE agent=? AND perm=?", (now_iso[11:19], actor, perm))
        conn.execute("INSERT INTO gate_logs (ts, actor, channel, perm, target, decision, reason) VALUES (?, ?, ?, ?, ?, 'ALLOWED', 'همیشه')", (now_iso, actor, channel, perm, target))
        conn.commit(); conn.close()
        return {"allowed": True, "actor": actor, "channel": channel, "perm": perm, "policy": "ALWAYS"}

    if state == 3 and conn.execute("SELECT 1 FROM learned_patterns WHERE agent=? AND perm=? AND pattern=?", (actor, perm, target)).fetchone():
        conn.execute("UPDATE learned_patterns SET hits = COALESCE(hits, 0) + 1 WHERE agent=? AND perm=? AND pattern=?", (actor, perm, target))
        h_row = conn.execute("SELECT COALESCE(hits, 0) FROM learned_patterns WHERE agent=? AND perm=? AND pattern=?", (actor, perm, target)).fetchone()
        hits_cnt = int(h_row[0]) if h_row else 1
        conn.execute("INSERT INTO gate_logs (ts, actor, channel, perm, target, decision, reason) VALUES (?, ?, ?, ?, ?, 'ALLOWED', 'الگوی یادگرفته')", (now_iso, actor, channel, perm, target))
        promoted = False
        if hits_cnt >= 3:
            conn.execute("INSERT INTO agent_perms (agent, perm, state, last_used) VALUES (?, ?, 1, ?) ON CONFLICT(agent, perm) DO UPDATE SET state=1, last_used=excluded.last_used", (actor, perm, now_iso[11:19]))
            promoted = True
        conn.commit(); conn.close()
        if promoted:
            try:
                from funcs.notif_ledger import log_notification
                log_notification("uac-gate", f"ارتقای خودکار مجوز {actor} ({perm})", f"الگوی «{target}» پس از {hits_cnt} بار استفاده موفق به وضعیت «همیشه» (state=1) ارتقا یافت.", urgency="normal")
            except Exception:
                pass
        return {"allowed": True, "actor": actor, "channel": channel, "perm": perm, "policy": "LEARNED", "hits": hits_cnt, "promoted_to_always": promoted}

    if _check_policy_green(target):
        conn.execute("INSERT INTO gate_logs (ts, actor, channel, perm, target, decision, reason) VALUES (?, ?, ?, ?, ?, 'ALLOWED', 'سیاست GREEN')", (now_iso, actor, channel, perm, target))
        conn.commit(); conn.close()
        return {"allowed": True, "actor": actor, "channel": channel, "perm": perm, "policy": "GREEN"}

    pol_rule = _get_policy_rule(target)
    if (state in (2, 3) or (pol_rule and pol_rule.get('risk') == 'YELLOW' and pol_rule.get('action') == 'ask_human')) and not approved_ok:
        if state == 3 and conn.execute("SELECT 1 FROM learned_patterns WHERE agent=? AND perm=? AND pattern=?", (actor, perm, target)).fetchone():
            conn.execute("INSERT INTO gate_logs (ts, actor, channel, perm, target, decision, reason) VALUES (?, ?, ?, ?, ?, 'ALLOWED', 'الگوی یادگرفته')", (now_iso, actor, channel, perm, target))
            conn.commit(); conn.close()
            return {"allowed": True, "actor": actor, "channel": channel, "perm": perm}
        req_id = f"jit_{int(now.timestamp()*1000)}"
        conn.execute("INSERT INTO gate_logs (ts, actor, channel, perm, target, decision, reason) VALUES (?, ?, ?, ?, ?, 'ASK', ?)", (now_iso, actor, channel, perm, target, req_id))
        conn.commit(); conn.close()
        send_jit_card(state, actor, perm, target, req_id)
        return {"allowed": False, "pending": True, "approval_id": req_id, "reason": "نیازمند تایید ادمین"}

    conn.execute("UPDATE agent_perms SET last_used=? WHERE agent=? AND perm=?", (now_iso[11:19], actor, perm))
    conn.execute("INSERT INTO gate_logs (ts, actor, channel, perm, target, decision, reason) VALUES (?, ?, ?, ?, ?, 'ALLOWED', 'مجاز')", (now_iso, actor, channel, perm, target))
    conn.commit(); conn.close()
    return {"allowed": True, "actor": actor, "channel": channel, "perm": perm}
