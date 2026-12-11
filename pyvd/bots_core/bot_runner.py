#!/usr/bin/env python3
import html, json, os, re, sys, time, urllib.request
from pathlib import Path

CCIL_ROOT = Path(os.environ.get("CCIL_ROOT", "/srv/bzrg"))
sys.path.insert(0, str(CCIL_ROOT / "agents"))
sys.path.insert(0, str(CCIL_ROOT / "services"))

from cycle_tracker import get_current_cycle_info
from loader import AGENTS_ROOT, run_agent_tool
from session_hub import (
    get_or_create_session,
    create_new_session,
    list_sessions,
    get_session_detail,
    resume_session,
    append_message,
    close_session_and_report,
    export_session_all_formats,
    pop_tg_msg_ids_for_cleanup,
    rename_session,
)
from shared.brain import enqueue_to_muse

BOT_DIR = Path(os.environ["BOT_DIR"])
TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ.get("ADMIN_ID", "274004907"))
STATE_FILE = BOT_DIR / "state.json"

NAV_WORDS = ("پنل", "منو", "منوی", "بخش", "ابزار", "سوپر", "panel", "menu")
BOT_CORE_LABEL = {
    "codr-bot": "Forge • 9Router",
    "blendr-bot": "Prism • 9Router",
    "Blendr": "Prism • 9Router",
    "crawlr-bot": "Intel • 9Router",
    "feynr-bot": "Feynman • 9Router",
    "uac-bot": "Ops • 9Router",
}

def tg(method: str, payload: dict = None):
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "X-Internal-Token": _sec_internal_token()}, method="POST")
    try:
        return json.loads(urllib.request.urlopen(req, timeout=25).read().decode("utf-8"))
    except Exception as e:
        return {"ok": False, "error": str(e)}

def tg_send_doc(chat_id: int, file_path: Path, caption: str = ""):
    if not file_path.exists():
        return
    boundary = f"----CCILBoundary{int(time.time()*1000)}"
    body = bytearray()
    for name, val in [("chat_id", str(chat_id)), ("caption", caption)]:
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n".encode("utf-8"))
    body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{file_path.name}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode("utf-8"))
    body.extend(file_path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TOKEN}/sendDocument",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=30).read()
    except Exception as e:
        print(f"[DOC ERR] {e}", flush=True)


_SEC_TOK_CACHE = {"ts": 0.0, "tok": ""}
def _sec_internal_token() -> str:
    if time.time() - _SEC_TOK_CACHE["ts"] < 60 and _SEC_TOK_CACHE["tok"]:
        return _SEC_TOK_CACHE["tok"]
    try:
        import importlib.util as _iu
        _sp = _iu.spec_from_file_location("swp_vm", "/srv/bzrg/teams/atsh/swp/vault/vault_manager.py")
        _vm = _iu.module_from_spec(_sp); _sp.loader.exec_module(_vm)
        _tok = _vm.get_secret("pub_registry_token") or _vm.get_secret("pub_a2a_gateway_token") or ""
        _SEC_TOK_CACHE["ts"] = time.time(); _SEC_TOK_CACHE["tok"] = _tok
        return _tok
    except Exception:
        return ""

def _team_for_bot(ag_ref: str) -> str:
    return "nuls" if ag_ref.startswith("nuls") else "muss"

def notify_team_spokesperson(team: str, text: str):
    env_p = Path(f"/srv/bzrg/{team}/spokesperson/.env")
    if not env_p.exists():
        return
    tok = ""
    for l in env_p.read_text(encoding="utf-8", errors="ignore").splitlines():
        if l.startswith("BOT_TOKEN=") or l.startswith("SPOKESPERSON_BOT_TOKEN=") or l.startswith("MUSS_BOT_TOKEN=") or l.startswith("NULS_BOT_TOKEN="):
            tok = l.split("=", 1)[1].strip()
            if tok:
                break
    if not tok:
        return
    try:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            data=json.dumps({"chat_id": ADMIN_ID, "text": text, "parse_mode": "HTML", "disable_notification": True}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Internal-Token": _sec_internal_token()},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=5).read()
    except Exception:
        pass

def load_roster() -> dict:
    d = json.loads((BOT_DIR / "roster.json").read_text(encoding="utf-8"))
    team_glob = d.get("team", "").strip()
    if team_glob.endswith("/*"):
        dept = team_glob[:-2]
        dept_dir = AGENTS_ROOT / dept
        if dept_dir.is_dir():
            discovered = [f"{dept}/{p.name}" for p in sorted(dept_dir.iterdir()) if p.is_dir() and (p / "UI.json").exists()]
            existing = list(d.get("agents", []))
            d["agents"] = list(dict.fromkeys(existing + discovered))
    return d

def load_agent_ui(ag_ref: str) -> dict:
    uif = AGENTS_ROOT / ag_ref / "UI.json"
    if uif.exists():
        try:
            return json.loads(uif.read_text(encoding="utf-8"))
        except Exception:
            pass
    short = ag_ref.split("/")[-1]
    return {"title": short, "menu_cmd": f"menu_{short}", "keywords": [short], "buttons": [], "commands": {}}

def load_state() -> dict:
    roster = load_roster()
    default_ag = roster["agents"][0] if roster.get("agents") else "muss/codr"
    if STATE_FILE.exists():
        try:
            d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if d.get("active_agent") in roster.get("agents", []):
                return d
        except Exception:
            pass
    return {"active_agent": default_ag, "offset": 0}

def save_state(st: dict):
    tmp = STATE_FILE.with_name(f".{STATE_FILE.name}.tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(json.dumps(st, ensure_ascii=False, indent=2))
        f.flush(); os.fsync(f.fileno())
    os.replace(tmp, STATE_FILE)

def get_uac_brain_label(ag_ref: str, fallback: str) -> str:
    ag_short = ag_ref.split("/")[-1]
    try:
        with urllib.request.urlopen(f"http://127.0.77.1:7010/uac/brain?agent={ag_short}", timeout=3) as r:
            br = json.loads(r.read().decode("utf-8")).get("brain", "9router")
            team_name = fallback.split("•")[0].strip()
            return f"{team_name} • {'MCPv' if br == 'mcpv' else '9Router'}"
    except Exception:
        return fallback

def exec_uac_action(action: str) -> str:
    from uac.funcs.dbg_mgr import set_dbg_mode
    from uac.funcs.debugger import render_dbg_history, run_selftest, sys_overview
    if action == "mode_dbg":
        set_dbg_mode("dbg")
        return sys_overview()
    if action == "mode_root":
        set_dbg_mode("root")
        return sys_overview()
    if action == "hist":
        return render_dbg_history()
    if action == "selftest":
        return run_selftest()
    return "عملیات انجام شد."

def render_department_plan(roster: dict) -> str:
    bot_name = roster.get("bot", BOT_DIR.name)
    agents = roster.get("agents", [])
    depts = sorted({a.split("/")[0] for a in agents if "/" in a})
    lines = [f"🗺️ <b>پلن اصلی و نقشه راه بخش [{bot_name}]</b>\n"]
    for d in depts:
        dir_md = AGENTS_ROOT / d / "DEPT.md"
        if dir_md.exists():
            snippet = "\n".join(dir_md.read_text(encoding="utf-8").splitlines()[:14])
            lines.append(f"📂 <b>دپارتمان {d}:</b>\n<pre>{html.escape(snippet)}</pre>")
    lines.append(
        "🚀 <b>فازهای عملیاتی CCIL:</b>\n"
        "✅ <b>فاز ۱–۶:</b> هسته UAC، ربات‌ها، دیباگر، OpenMausBot و SWP\n"
        "✅ <b>فاز ۷:</b> اتصال صف به هسته‌های اجرایی (Forge, Prism, Intel, Ops)\n"
        "✅ <b>فاز ۸:</b> روتر عمل‌گرای Strict Action-First فعال\n"
        "⏳ <b>فاز ۹:</b> DAV Oracle چندزمانی و اتوماسیون پیشرفته"
    )
    return "\n".join(lines)


def render_history_view(bot_tag: str) -> tuple[str, dict]:
    items = list_sessions(bot_tag, limit=8)
    if not items:
        return "🗂️ هنوز هیچ نشستی برای این بات ثبت نشده است.", {"inline_keyboard": [[{"text": "🆕 شروع نشست جدید", "callback_data": "bot:newses"}]]}
    lines = [f"🗂️ <b>[تاریخچه نشست‌های {html.escape(bot_tag)}]</b>\n"]
    btns = []
    for s in items:
        dot = "🟢" if s["status"] == "ACTIVE" else "⚪"
        t_short = html.escape((s["title"] or s["session_id"])[:34])
        dt = (s["updated_at"] or "")[:16].replace("T", " ")
        lines.append(f"{dot} /s_{s['session_id']} — <b>{t_short}</b> ({s['msg_count']} پیام • {dt})")
        btns.append([{"text": f"{dot} {t_short} ({s['msg_count']})", "callback_data": f"ses:view:{s['session_id']}"}])
    btns.append([{"text": "🆕 نشست جدید", "callback_data": "bot:newses"}, {"text": "🌐 سوپر پنل", "callback_data": "bot:super"}])
    return "\n".join(lines), {"inline_keyboard": btns}

def render_session_detail(sid: str) -> tuple[str, dict]:
    d = get_session_detail(sid)
    if not d:
        return f"⚠️ نشست <code>/s_{html.escape(sid)}</code> یافت نشد.", {"inline_keyboard": [[{"text": "🗂️ تاریخچه", "callback_data": "bot:history"}]]}
    msgs = d.get("messages", [])[-8:]
    lines = [
        f"💬 <b>نشست:</b> {html.escape(d.get('title') or sid)} (<code>/s_{sid}</code>)",
        f"📌 <b>وضعیت:</b> {d.get('status')} | <b>کل پیام‌ها:</b> {d.get('msg_count', 0)}",
        ""
    ]
    for m in msgs:
        snd = html.escape(str(m.get("sender", "?")))
        tm = html.escape(str(m.get("ts", ""))[11:16])
        txt_m = html.escape(str(m.get("text", ""))[:260])
        lines.append(f"• <b>[{tm}] {snd}:</b> {txt_m}")
    kb = {"inline_keyboard": [
        [{"text": "▶️ ادامه همین نشست", "callback_data": f"ses:resume:{sid}"}, {"text": "✏️ تغییر نام", "callback_data": f"ses:rename:{sid}"}],
        [{"text": "📄 HTML", "callback_data": f"ses:export:{sid}:html"}, {"text": "📑 PDF", "callback_data": f"ses:export:{sid}:pdf"}, {"text": "📝 MD", "callback_data": f"ses:export:{sid}:md"}],
        [{"text": "🧹 پاکسازی از چت", "callback_data": f"ses:clean:{sid}"}, {"text": "🗂️ تاریخچه", "callback_data": "bot:history"}],
    ]}
    return "\n".join(lines)[:3900], kb

def render_super_panel(st: dict) -> tuple[str, dict]:
    roster = load_roster()
    bot_name = roster.get("bot", BOT_DIR.name)
    active = st["active_agent"]
    rows = []
    summary_lines = [
        f"🌐 <b>سوپر پنل جامع [{bot_name}]</b>",
        f"📌 <b>ایجنت پیش‌فرض فعلی:</b> <code>{active}</code>\n",
    ]
    for ag in roster.get("agents", []):
        ui = load_agent_ui(ag)
        short = ag.split("/")[-1]
        mark = "✅ " if ag == active else "🔹 "
        rows.append([{"text": f"{mark}باز کردن پنل {ui.get('title', short)}", "callback_data": f"bot:panel:{ag}"}])
        q_btns = []
        for cname, cspec in list(ui.get("commands", {}).items())[:3]:
            label = cspec.get("label") or cname.replace("cmd_", "")
            q_btns.append({"text": f"⚡ {label}", "callback_data": f"bot:cmd:{ag}:{cname}"})
        if q_btns:
            rows.append(q_btns)
        cmds_txt = " | ".join(f"/{c}" for c in ui.get("commands", {}).keys()) or "-"
        summary_lines.append(f"• <b>{ui.get('title', short)}</b>: {cmds_txt}")

    rows.append([{"text": "🗂️ تاریخچه چت‌ها", "callback_data": "bot:history"}, {"text": "🆕 نشست جدید", "callback_data": "bot:newses"}])
    rows.append([{"text": "🗺️ پلن اصلی و نقشه راه بخش", "callback_data": "bot:plan"}])
    summary_lines.append("\n<i>💡 نیازی به زدن منو نیست؛ دستور یا توضیح خود را بنویسید تا مستقیماً اجرا شود.</i>")
    return "\n".join(summary_lines), {"inline_keyboard": rows}

def render_panel(st: dict) -> tuple[str, dict]:
    roster = load_roster()
    bot_name = roster.get("bot", BOT_DIR.name)
    active = st["active_agent"]
    ui = load_agent_ui(active)

    ag_btns = []
    for ag in roster.get("agents", []):
        short = ag.split("/")[-1]
        mark = "✅ " if ag == active else "🤖 "
        ag_btns.append({"text": f"{mark}{short}", "callback_data": f"bot:sel:{ag}"})
    rows = [ag_btns[i:i+3] for i in range(0, len(ag_btns), 3)]

    for brow in ui.get("buttons", []):
        r_btns = []
        for b in brow:
            if "cmd" in b:
                r_btns.append({"text": b["text"], "callback_data": f"bot:cmd:{active}:{b['cmd']}"})
            elif "tool" in b:
                r_btns.append({"text": b["text"], "callback_data": f"bot:tool:{active}:{b['tool']}"})
        if r_btns:
            rows.append(r_btns)

    rows.append([
        {"text": "🗂️ تاریخچه", "callback_data": "bot:history"},
        {"text": "🌐 سوپر پنل", "callback_data": "bot:super"},
        {"text": "🗺️ نقشه راه", "callback_data": "bot:plan"},
    ])
    cmds_hint = " | ".join(f"/{c}" for c in ui.get("commands", {}).keys()) or "-"
    txt = (
        f"🎛️ <b>[ربات {bot_name}]</b>\n"
        f"📌 <b>پنل فعال:</b> {ui.get('title', active)} (<code>{active}</code>)\n"
        f"⚡ <b>دستورهای سریع:</b> {cmds_hint}"
    )
    return txt, {"inline_keyboard": rows}

def run_command_spec(ag_ref: str, spec: dict, arg_raw: str = "") -> str:
    if "uac_action" in spec:
        return exec_uac_action(spec["uac_action"])
    if "tool" in spec:
        app_id = ""
        tokens = arg_raw.split()
        if tokens and tokens[-1].startswith("jit_"):
            app_id = tokens.pop()
            arg_raw = " ".join(tokens).strip()
        params = {}
        if arg_raw.startswith("{"):
            try:
                params = json.loads(arg_raw)
            except Exception as je:
                return f"⚠️ فرمت JSON ورودی نامعتبر است: <code>{html.escape(str(je))}</code>"
        elif arg_raw.startswith("http"):
            params = {"url": arg_raw}
        elif arg_raw.startswith("/"):
            params = {"path": arg_raw}
        elif arg_raw:
            params = {"query": arg_raw, "goal": arg_raw}
        dept, ag = ag_ref.split("/", 1)
        res = run_agent_tool(dept, ag, spec["tool"], params, approval_id=app_id)
        out = json.dumps(res, ensure_ascii=False, indent=2)[:3300]
        return f"🧰 <b>نتیجه {ag_ref} / {spec['tool']}:</b>\n<pre>{html.escape(out)}</pre>"
    return "اجرا شد."

def classify_nav_intent(text: str, roster_agents: list) -> tuple[str, list[str]]:
    """
    روتر Strict Action-First:
    فقط وقتی کاربر صراحتاً کلمه‌ای از NAV_WORDS (مثل پنل/منو/ابزار) را بنویسد وارد حالت ناوبری می‌شود.
    در غیر این صورت هیچ منویی مزاحم گفتگوی کاربر نمی‌شود و پیام مستقیماً اجرا می‌گردد.
    """
    q = text.strip().lower()
    words = q.split()
    has_nav_word = any(nw in q for nw in NAV_WORDS)
    if not has_nav_word or len(words) > 6:
        return "none", []

    matched = []
    for ag in roster_agents:
        ui = load_agent_ui(ag)
        short = ag.split("/")[-1].lower()
        kws = [short] + [k.lower() for k in ui.get("keywords", [])]
        if any(k in q for k in kws):
            matched.append(ag)

    if len(matched) == 1:
        return "single", matched
    if len(matched) == 2:
        return "dual", matched
    return "ambiguous", roster_agents

def handle_update(upd: dict, st: dict):
    roster = load_roster()
    roster_agents = roster.get("agents", [])
    if "callback_query" in upd:
        cb = upd["callback_query"]
        cdata = cb.get("data", "")
        if cdata.startswith(("ses:resume:", "ses:clean:", "mem:")) or cdata == "bot:super":
            try:
                _cb_req = urllib.request.Request(
                    "http://127.0.77.1:7050/callback",
                    data=json.dumps({"callback_query": cb, "bot": roster.get("bot", BOT_DIR.name), "agent": st.get("active_agent", "")}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Internal-Token": _sec_internal_token()},
                    method="POST",
                )
                urllib.request.urlopen(_cb_req, timeout=5)
                return
            except Exception as _cbe:
                print(f"[CALLBACK ERR] {_cbe}", flush=True)
        cb = upd["callback_query"]
        cid = (cb.get("message") or {}).get("chat", {}).get("id")
        mid = (cb.get("message") or {}).get("message_id")
        cdata = cb.get("data", "")
        tg("answerCallbackQuery", {"callback_query_id": cb.get("id")})
        if cid != ADMIN_ID:
            return

        # هندلر دکمه‌های نشست (خروجی فایل / پاکسازی چت / تغییر نام)
        if cdata.startswith("ses:"):
            sp = (cdata + "::::").split(":")
            act, sid = sp[1], sp[2]
            if act == "view" and sid:
                t, kb = render_session_detail(sid)
                tg("editMessageText", {"chat_id": cid, "message_id": mid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
                return
            if act == "resume" and sid:
                bot_tag = roster.get("bot", BOT_DIR.name)
                resume_session(sid, bot_tag)
                st["active_session_id"] = sid
                save_state(st)
                tg("sendMessage", {"chat_id": cid, "text": f"▶️ نشست <code>/s_{sid}</code> دوباره فعال شد. پیام بعدی شما در همین نشست ثبت می‌شود.", "parse_mode": "HTML"})
                return
            if act == "export" and sid:
                fmt = sp[3] or "pdf"
                files = export_session_all_formats(sid)
                if fmt == "html" and files.get("reader_url"):
                    tg("sendMessage", {"chat_id": cid, "text": f"🌐 لینک مشاهده وب نشست <code>/s_{sid}</code>:\n{files['reader_url']}", "parse_mode": "HTML"})
                    return
                target_f = files.get(fmt)
                if target_f:
                    tg_send_doc(cid, Path(target_f), caption=f"📄 گزارش نشست /s_{sid} ({fmt.upper()})")
                return
            if act == "clean" and sid:
                mids = pop_tg_msg_ids_for_cleanup(sid)
                deleted = 0
                for m_del in mids:
                    r_del = tg("deleteMessage", {"chat_id": cid, "message_id": m_del})
                    if r_del.get("ok"):
                        deleted += 1
                tg("sendMessage", {"chat_id": cid, "text": f"🧹 {deleted} پیام مربوط به نشست <code>/s_{sid}</code> پاکسازی شد.", "parse_mode": "HTML"})
                return
            if act == "rename" and sid:
                st["awaiting_rename_sid"] = sid
                save_state(st)
                tg("sendMessage", {"chat_id": cid, "text": f"✏️ عنوان جدید را برای نشست <code>/s_{sid}</code> بنویسید:", "parse_mode": "HTML"})
                return

        p = (cdata + ":::::").split(":")
        if p[1] == "history":
            t, kb = render_history_view(roster.get("bot", BOT_DIR.name))
            tg("editMessageText", {"chat_id": cid, "message_id": mid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
            return
        if p[1] == "newses":
            bot_tag = roster.get("bot", BOT_DIR.name)
            ses = create_new_session(bot_tag, f"نشست جدید {bot_tag}")
            st["active_session_id"] = ses["session_id"]
            st["session_prompt_sent"] = True
            save_state(st)
            tg("sendMessage", {"chat_id": cid, "text": f"🆕 نشست جدید <code>/s_{ses['session_id']}</code> ساخته شد. پیام خود را بنویسید.", "parse_mode": "HTML"})
            return
        if p[1] == "super":
            t, kb = render_super_panel(st)
            tg("editMessageText", {"chat_id": cid, "message_id": mid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
            return
        if p[1] == "plan":
            t = render_department_plan(roster)
            kb = {"inline_keyboard": [[{"text": "🌐 بازگشت به سوپر پنل", "callback_data": "bot:super"}]]}
            tg("editMessageText", {"chat_id": cid, "message_id": mid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
            return
        if p[1] == "dual" and p[2] and p[3]:
            for ag in (p[2], p[3]):
                if ag in roster_agents:
                    st["active_agent"] = ag
                    t, kb = render_panel(st)
                    tg("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
            save_state(st)
            return
        if p[1] in ("sel", "panel") and p[2] in roster_agents:
            st["active_agent"] = p[2]
            save_state(st)
        elif p[1] == "cmd" and p[2] and p[3]:
            ui = load_agent_ui(p[2])
            spec = ui.get("commands", {}).get(p[3], {})
            out = run_command_spec(p[2], spec)
            tg("sendMessage", {"chat_id": cid, "text": out, "parse_mode": "HTML"})
            return
        elif p[1] == "tool" and p[2] and p[3]:
            out = run_command_spec(p[2], {"tool": p[3]})
            tg("sendMessage", {"chat_id": cid, "text": out, "parse_mode": "HTML"})
            return
        t, kb = render_panel(st)
        tg("editMessageText", {"chat_id": cid, "message_id": mid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
        return

    msg = upd.get("message") or {}
    cid = (msg.get("chat") or {}).get("id")
    txt = (msg.get("text") or "").strip()
    if cid != ADMIN_ID or not txt:
        return

    if txt in ("/panel", "/super", "سوپر پنل", "پنل", "پنل مدیر"):
        t, kb = render_super_panel(st)
        tg("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
        return

    if txt == "/start":
        intro_txt = ""
        try:
            profs = json.loads(Path("/srv/bzrg/pyvd/bots_core/bot_profiles.json").read_text(encoding="utf-8"))
            btag = roster.get("bot", BOT_DIR.name)
            for _p in profs:
                if _p.get("bot") == btag and _p.get("intro"):
                    intro_txt = _p["intro"] + "\n\n"
                    break
        except Exception:
            pass
        t, kb = render_panel(st)
        tg("sendMessage", {"chat_id": cid, "text": intro_txt + t, "parse_mode": "HTML", "reply_markup": kb})
        return

    if txt in ("/history", "/sessions", "تاریخچه", "تاریخچه چت"):
        t, kb = render_history_view(roster.get("bot", BOT_DIR.name))
        tg("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
        return

    if txt.startswith("/s_"):
        sid = txt[3:].split("@")[0].strip()
        t, kb = render_session_detail(sid)
        tg("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
        return

    if txt.strip() in ("/new", "نشست جدید"):
        bot_tag = roster.get("bot", BOT_DIR.name)
        ses = create_new_session(bot_tag, f"نشست جدید {bot_tag}")
        st["active_session_id"] = ses["session_id"]
        st["session_prompt_sent"] = True
        save_state(st)
        tg("sendMessage", {"chat_id": cid, "text": f"🆕 نشست جدید <code>/s_{ses['session_id']}</code> ساخته شد. پیام خود را بنویسید.", "parse_mode": "HTML"})
        return

    if txt.startswith("/"):
        parts = txt[1:].split(" ", 1)
        cmd_name = parts[0].strip()
        arg_raw = parts[1].strip() if len(parts) > 1 else ""
        for ag in roster_agents:
            ui = load_agent_ui(ag)
            if cmd_name == ui.get("menu_cmd"):
                st["active_agent"] = ag
                save_state(st)
                t, kb = render_panel(st)
                tg("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
                return
            if cmd_name in ui.get("commands", {}):
                st["active_agent"] = ag
                save_state(st)
                out = run_command_spec(ag, ui["commands"][cmd_name], arg_raw)
                tg("sendMessage", {"chat_id": cid, "text": out, "parse_mode": "HTML"})
                return

    mode, targets = classify_nav_intent(txt, roster_agents)
    if mode == "single":
        st["active_agent"] = targets[0]
        save_state(st)
        t, kb = render_panel(st)
        tg("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
        return
    if mode == "dual":
        ag1, ag2 = targets[0], targets[1]
        t1 = load_agent_ui(ag1).get("title", ag1.split("/")[-1])
        t2 = load_agent_ui(ag2).get("title", ag2.split("/")[-1])
        kb = {"inline_keyboard": [
            [{"text": f"✅ بله، جفت پنل‌های {t1} و {t2} را باز کن", "callback_data": f"bot:dual:{ag1}:{ag2}"}],
            [
                {"text": f"فقط {t1}", "callback_data": f"bot:panel:{ag1}"},
                {"text": f"فقط {t2}", "callback_data": f"bot:panel:{ag2}"},
            ],
        ]}
        tg("sendMessage", {"chat_id": cid, "text": f"🎛️ می‌خوای جفت پنل‌های <b>{t1}</b> و <b>{t2}</b> رو برات باز کنم؟", "parse_mode": "HTML", "reply_markup": kb})
        return
    if mode == "ambiguous":
        btns = [[{"text": f"🎛️ {load_agent_ui(a).get('title', a.split('/')[-1])}", "callback_data": f"bot:panel:{a}"}] for a in targets]
        btns.append([{"text": "🌐 سوپر پنل (همه بخش‌ها + نقشه راه)", "callback_data": "bot:super"}])
        tg("sendMessage", {"chat_id": cid, "text": "🤔 دقیقاً کدوم پنل رو باز کنم؟", "parse_mode": "HTML", "reply_markup": {"inline_keyboard": btns}})
        return

    if txt.strip().startswith("نام نشست:") or txt.strip().startswith("اسم نشست:"):
        new_t = txt.split(":", 1)[1].strip()
        if st.get("active_session_id") and new_t:
            rename_session(st["active_session_id"], new_t)
            tg("sendMessage", {"chat_id": cid, "text": f"✅ نام نشست به <b>{html.escape(new_t)}</b> تغییر یافت.", "parse_mode": "HTML"})
            return

    if txt.strip() in ("سلام", "سلام!", "/new", "نشست جدید") and not st.get("session_prompt_sent"):
        bot_tag = roster.get("bot", BOT_DIR.name)
        team = _team_for_bot(st["active_agent"])
        ses = get_or_create_session(bot_tag, txt)
        st["active_session_id"] = ses["session_id"]
        st["session_prompt_sent"] = True
        save_state(st)
        notify_team_spokesperson(team, f"🗂 <b>[سخنگوی {team}]</b> نشست <code>/s_{ses['session_id']}</code> در بات <b>{bot_tag}</b> (ایجنت: <code>{st['active_agent']}</code>) فعال شد.")
        kb = {"inline_keyboard": [
            [{"text": "▶️ ادامه همین نشست", "callback_data": f"bot:panel:{st['active_agent']}"}, {"text": "🆕 نشست جدید", "callback_data": "bot:super"}],
        ]}
        tg("sendMessage", {
            "chat_id": cid,
            "text": (
                f"👋 سلام! نشست تیمی <code>/s_{ses['session_id']}</code> با ایجنت <b>{st['active_agent']}</b> آماده است.\n"
                f"<i>(اطلاعیه به سخنگوی تیم {team} هم ثبت شد؛ برای تغییر نام بنویسید:</i> <code>نام نشست: عنوان دلخواه</code><i>)</i>"
            ),
            "parse_mode": "HTML",
            "reply_markup": kb,
        })
        return

    if txt.strip() in ("/close", "/end", "پایان نشست"):
        bot_tag = roster.get("bot", BOT_DIR.name)
        team = _team_for_bot(st["active_agent"])
        ses = get_or_create_session(bot_tag, txt)
        rep_t, rep_kb = close_session_and_report(ses["session_id"])
        st.pop("announced_sid", None)
        save_state(st)
        notify_team_spokesperson(team, f"🔴 <b>[پایان نشست /s_{ses['session_id']}]</b>\n" + rep_t[:1500])
        tg("sendMessage", {"chat_id": cid, "text": rep_t, "parse_mode": "HTML", "reply_markup": rep_kb})
        return

    if st.get("awaiting_rename_sid") and txt and not txt.startswith("/"):
        rsid = st.pop("awaiting_rename_sid")
        save_state(st)
        rename_session(rsid, txt)
        tg("sendMessage", {"chat_id": cid, "text": f"✅ عنوان نشست <code>/s_{rsid}</code> به <b>{html.escape(txt)}</b> تغییر یافت.", "parse_mode": "HTML"})
        return

    bot_tag = roster.get("bot", BOT_DIR.name)
    team = _team_for_bot(st["active_agent"])
    core_lbl = get_uac_brain_label(st['active_agent'], BOT_CORE_LABEL.get(bot_tag, "Forge • 9Router"))
    ses = get_or_create_session(bot_tag, txt)
    is_new_ses = (st.get("announced_sid") != ses["session_id"])
    if is_new_ses:
        st["announced_sid"] = ses["session_id"]
        save_state(st)
        notify_team_spokesperson(
            team,
            f"🟢 <b>[شروع نشست /s_{ses['session_id']}]</b>\n"
            f"🤖 بات: <b>{html.escape(bot_tag)}</b> | ایجنت: <code>{html.escape(st['active_agent'])}</code> | هسته: <b>{html.escape(core_lbl)}</b>"
        )
    append_message(ses["session_id"], "User", txt, tg_msg_id=msg.get("message_id"))
    is_mcpv = "MCPv" in core_lbl
    if is_mcpv:
        try:
            sec_req = urllib.request.Request(
                "http://127.0.77.1:7050/webhook",
                data=json.dumps({"bot": bot_tag, "agent": st["active_agent"], "text": txt, "conv": f"{bot_tag}:{cid}", "chat_id": cid, "user_id": cid}, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Internal-Token": _sec_internal_token()},
                method="POST",
            )
            sec_res = json.loads(urllib.request.urlopen(sec_req, timeout=40).read().decode("utf-8"))
            if sec_res.get("route") == "simple" and sec_res.get("accepted"):
                return
            if sec_res.get("route") == "simple" and sec_res.get("reply"):
                ans_txt = sec_res["reply"]
                rr = tg("sendMessage", {"chat_id": cid, "text": ans_txt})
                rmid = ((rr or {}).get("result") or {}).get("message_id")
                append_message(ses["session_id"], "Secretary (9R)", ans_txt, tg_msg_id=rmid)
                return
            if sec_res.get("ack_sent"):
                return
            rec_text = "⏳ <i>در صف بررسی (~۱ دقیقه)...</i>"
            rr = tg("sendMessage", {"chat_id": cid, "text": rec_text, "parse_mode": "HTML"})
            rmid = ((rr or {}).get("result") or {}).get("message_id")
            if rmid:
                append_message(ses["session_id"], "System", "receipt", tg_msg_id=rmid)
            return
        except Exception as _se:
            print("SECRETARY_UNAVAILABLE_FALLBACK:", _se, flush=True)

    enqueue_to_muse(f"{bot_tag}:{st['active_agent']}", cid, f"[{bot_tag} -> {st['active_agent']}] {txt}")
    rec_text = (
        (f"🧠 نشست <code>/s_{ses['session_id']}</code> ({core_lbl}) | " if is_new_ses else "")
        + ("⏳ <i>در صف میوز (~۱ دقیقه)...</i>" if is_mcpv else "⚡ <i>در حال پردازش (9R)...</i>")
    )
    rr = tg("sendMessage", {"chat_id": cid, "text": rec_text, "parse_mode": "HTML"})
    rmid = ((rr or {}).get("result") or {}).get("message_id")
    if rmid:
        append_message(ses["session_id"], "System", "receipt", tg_msg_id=rmid)

def main():
    tg("deleteWebhook", {"drop_pending_updates": False})
    st = load_state()
    while True:
        res = tg("getUpdates", {"offset": st.get("offset", 0), "timeout": 20})
        for upd in res.get("result", []):
            try:
                handle_update(upd, st)
                st["offset"] = upd["update_id"] + 1
                save_state(st)
            except Exception as e:
                print("ERR:", e, flush=True)
        time.sleep(0.5)

if __name__ == "__main__":
    main()
