from .notif_center import _sync_from_db_and_logs
from funcs.battery_tehran import _format_channel_status_line
from .db import PERMS, STATE_META, TEAMS, get_db, get_agent_brain
from .swp_view import render_swp_panel, render_swp_orphans, render_swp_query_results

ORACLE = {
    "home": "اوراکل (DAV): مجوزها را بر اساس تیم کنترل کنید، تاریخچه نوتیف‌ها و مشاوره‌های DAV را ببینید یا وارد پنل سِپ شوید.",
    "indep": "تیم مستقل: امنیت (UAC)، پیش‌بینی ریسک (DAV) و بکاپ (سِپ).",
    "muss": "تیم موسز: طراحی و پژوهش (codr، scout، ment). حالت 🟡 باعث یادگیری الگوهای مجاز می‌شود.",
    "nuls": "تیم نالز: اجرایی و زیرساخت (forge، gate، intel، ops، prism). توصیه برای اجرا: 🔵 پرسیدن.",
}

def _dailybot_wh_badge() -> str:
    import json, time, urllib.request
    from pathlib import Path
    cache_p = Path("/srv/bzrg/teams/atsh/history/dailybot_wh_cache.json")
    now = time.time()
    if cache_p.exists():
        try:
            c = json.loads(cache_p.read_text(encoding="utf-8"))
            if now - float(c.get("ts", 0)) < 60:
                return c.get("badge", "🔴 خطا")
        except Exception:
            pass
    badge = "🔴 خطا"
    try:
        from .vault_manager import get_pub_secret
        reg_p = Path("/srv/bzrg/pyvd/bots_core/registry.json")
        bk = "pub_admin_bot_token"
        if reg_p.exists():
            bk = json.loads(reg_p.read_text(encoding="utf-8")).get("daily-bot", {}).get("bot_token_key", bk)
        tok = get_pub_secret(bk)
        if tok:
            with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/getWebhookInfo", timeout=3) as r:
                res = json.loads(r.read().decode("utf-8")).get("result", {})
                if res.get("url"):
                    badge = "🟢 وب‌هوک OK"
    except Exception:
        pass
    try:
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        cache_p.write_text(json.dumps({"ts": now, "badge": badge}), encoding="utf-8")
    except Exception:
        pass
    return badge

def render_home():
    import shutil
    conn = get_db()
    pend_cnt = conn.execute("SELECT COUNT(*) FROM notifications WHERE category='approval' AND status='pending'").fetchone()[0]
    gate_cnt = conn.execute("SELECT COUNT(*) FROM gate_logs").fetchone()[0]
    conn.close()
    tot_ntf = len(_sync_from_db_and_logs())
    notif_lbl = f"🔔 نوتیف‌ها ({pend_cnt} منتظر / {tot_ntf})" if pend_cnt else f"🔔 نوتیف‌ها ({tot_ntf})"
    du = shutil.disk_usage("/")
    disk_pct = round((du.used / du.total) * 100, 1)
    last_swp = "—"
    try:
        import sqlite3
        sconn = sqlite3.connect("/srv/bzrg/teams/atsh/swp/swp_ledger.db")
        r = sconn.execute("SELECT v FROM runtime_kv WHERE k='last_orphan_scan'").fetchone()
        if r and r[0]:
            last_swp = str(r[0])[:10]
        sconn.close()
    except Exception:
        pass
    wh_badge = _dailybot_wh_badge()
    txt = "🛡️ <b>[UAC · مرکز حاکمیت]</b>\n\n🔮 <i>مدیریت مجوزهای تیم‌ها، تاریخچه نوتیفیکیشن‌ها (مجوزها / مشاوره DAV و گزارش‌ها) و پنل سِپ.</i>"
    kb = {"inline_keyboard": [
        [{"text": "👥 تیم‌ها و ایجنت‌ها", "callback_data": "uac:teams:home"}, {"text": "🤖 بات‌ها", "callback_data": "uac:bots:list"}],
        [{"text": notif_lbl, "callback_data": "uac:notif:all:1"}, {"text": f"📜 لاگ‌های گیت ({gate_cnt})", "callback_data": "uac:logs:1"}],
        [{"text": "🔋 باتری و کانال‌ها", "callback_data": "uac:menu:channels"}, {"text": "🔑 خزانه توکن‌ها", "callback_data": "uac:vault:home"}],
        [{"text": f"🤖 بات روزمرگی ({wh_badge})", "callback_data": "uac:pub:home"}, {"text": f"📦 سپ · دفتر کل و انباره (دیسک {disk_pct}% | آخرین جاروب: {last_swp})", "callback_data": "uac:swp:home"}],
        [{"text": "🛠️ دیباگر", "callback_data": "uac:debug:home"}],
    ]}
    return txt, kb

def render_notifications(cat: str = "all", page: int = 1):
    from funcs.notif_center import render_notif_center
    return render_notif_center(cat, page)
def render_notification_detail(nid: str, cat: str = "all", page: int = 1):
    from funcs.notif_center import render_notif_detail_v2
    return render_notif_detail_v2(nid, cat, page)
def render_team(tk: str):
    import json, subprocess
    from datetime import datetime, timedelta, timezone
    from pathlib import Path
    ti = TEAMS.get(tk, TEAMS["indep"]); conn = get_db()
    perm_order = ["web", "read", "exec", "write", "telegram"]
    dot_map = {0: "🔴", 1: "🟢", 2: "🔵", 3: "🟡"}
    lines = [
        f"<b>[{ti['title']}]</b>",
        "<i>ترتیب: W(وب) R(خواندن) X(اجرا) Wr(نوشتن) T(تلگرام)</i>",
        "<i>پایان خط: 💬 هفته/کل | مغز: 9R / m</i>\n",
    ]
    cs_p = Path("/srv/bzrg/teams/atsh/history/chat_sessions.json")
    cs_data = {}
    if cs_p.exists():
        try:
            cs_data = json.loads(cs_p.read_text(encoding="utf-8"))
        except Exception:
            cs_data = {}
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()

    btns, row = [], []
    for ag in ti["agents"]:
        st_rows = {r["perm"]: r["state"] for r in conn.execute("SELECT perm, state FROM agent_perms WHERE agent=?", (ag,)).fetchall()}
        dots = "".join(dot_map.get(st_rows.get(pk, 0), "⚪") for pk in perm_order)
        br = get_agent_brain(ag)
        br_short = "m" if br == "mcpv" else "9R"

        tot_h, wk_h = 0, 0
        for _, info in (cs_data.items() if isinstance(cs_data, dict) else []):
            if isinstance(info, dict) and (ag in str(info.get("agent", "")) or ag in str(info.get("bot", ""))):
                tot_h += 1
                if str(info.get("created_at", "")) >= week_ago:
                    wk_h += 1

        t_cnt = 0
        for idx_f in Path("/srv/bzrg/agents").glob(f"*/{ag}/TOOLS_INDEX.json"):
            try:
                t_cnt = len(json.loads(idx_f.read_text(encoding="utf-8")).get("tools", []))
            except Exception:
                pass

        err_cnt = conn.execute("SELECT COUNT(*) FROM gate_logs WHERE actor=? AND decision='DENIED'", (ag,)).fetchone()[0]
        svc_map = {"uac": "bzrg-uac", "gate": "bzrg-gate", "scout": "bzrg-scout"}
        if ag in svc_map:
            is_act = subprocess.run(["systemctl", "is-active", svc_map[ag]], capture_output=True, text=True).stdout.strip() == "active"
            st_lbl = "🟢 فعال" if is_act else "🔴 متوقف"
        else:
            st_lbl = "🟢 آماده"

        lines.append(f"• <b>{ag}</b> [{dots}] | 💬 {wk_h}/{tot_h} | <code>{br_short}</code>")
        lines.append(f"   └ {st_lbl} | 🧰 {t_cnt} ابزار | ⚠️ {err_cnt} خطا")
        row.append({"text": ag, "callback_data": f"uac:ag:{ag}:{tk}"})
        if len(row) == 2:
            btns.append(row); row = []
    conn.close()
    if row:
        btns.append(row)
    from .retention_engine import load_retention_config
    rcfg_bots = load_retention_config().get("bots", {})
    team_bot = "uac-bot" if tk == "indep" else ("muss-spokesperson" if tk == "muss" else "nuls-spokesperson")
    rb = rcfg_bots.get(team_bot, {"cold": "weekly", "clean": "weekly"})
    lines.append(f"\n⚙️ <b>نگهداری تاریخچه تیم ({team_bot}):</b> cold=<code>{rb['cold']}</code> | clean=<code>{rb['clean']}</code>")
    btns.append([{"text": f"❄️ {rb['cold']}", "callback_data": f"uac:ret_cyc:{team_bot}:cold:{tk}"}, {"text": f"🧹 {rb['clean']}", "callback_data": f"uac:ret_cyc:{team_bot}:clean:{tk}"}])
    btns.append([{"text": "⬅️ تیم‌ها", "callback_data": "uac:teams:home"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}])
    return "\n".join(lines), {"inline_keyboard": btns}

def render_agent_detail(ag: str, tk: str = "indep"):
    conn = get_db()
    st_map = {r["perm"]: (r["state"], r["last_used"]) for r in conn.execute("SELECT perm, state, last_used FROM agent_perms WHERE agent=?", (ag,)).fetchall()}
    logs = conn.execute("SELECT ts, perm, decision FROM gate_logs WHERE actor=? ORDER BY id DESC LIMIT 3", (ag,)).fetchall(); conn.close()
    br = get_agent_brain(ag)
    br_lbl = "🧠 9Router (API)" if br == "9router" else "⚡ MCPv (MCP)"
    lines = [f"🔧 <b>[مجوزهای {ag.upper()}]</b> | {br_lbl}\n(انتخاب مستقیم: 🔴 رد | 🟢 مجاز | 🔵 پرسیدن | 🟡 یادگرفتن)\n"]
    btns = []
    icons = ["🔴", "🟢", "🔵", "🟡"]
    for pk, pl in PERMS:
        st, lu = st_map.get(pk, (0, "-")); s_lbl = STATE_META[st]
        lines.append(f"• {pl}: <b>{s_lbl}</b> <i>({lu})</i>")
        row = [{"text": pl.split()[-1], "callback_data": "uac:noop"}]
        for idx, ic in enumerate(icons):
            row.append({"text": f"{ic}✓" if st == idx else ic, "callback_data": f"uac:set:{ag}:{pk}:{idx}:{tk}"})
        btns.append(row)
    for lg in logs: lines.append(f"  ▫️ <code>{lg['ts'][11:19]}</code> | {lg['perm']} ⬅️ {lg['decision']}")
    if ag == "swp": btns.append([{"text": "📦 پنل اختصاصی سِپ", "callback_data": "uac:swp:home"}])
    next_br = "mcpv" if br == "9router" else "9router"
    btns.append([{"text": "🧰 ابزارها و دستورها", "callback_data": f"uac:agtools:{ag}:{tk}"}])
    btns.append([
        {"text": "📊 نوتیف‌ها", "callback_data": f"uac:agnotif:{ag}:{tk}"},
        {"text": "💬 هیستوری", "callback_data": f"uac:aghist:{ag}:{tk}"},
    ])
    btns.append([{"text": f"🔄 تغییر مغز پیش‌فرض به {next_br}", "callback_data": f"uac:brain:{ag}:{tk}"}])
    btns.append([{"text": "⬅️ تیم", "callback_data": f"uac:team:{tk}"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}])
    return "\n".join(lines), {"inline_keyboard": btns}

def render_logs(page: int = 1):
    page = max(1, page); conn = get_db()
    rows = conn.execute("SELECT ts, actor, perm, decision FROM gate_logs ORDER BY id DESC LIMIT 8 OFFSET ?", ((page-1)*8,)).fetchall(); conn.close()
    lines = [f"📜 <b>[گزارش مجوزهای گذشته — صفحه {page}]</b>\n"] + ([f"• <code>{r['ts'][11:19]}</code> | <b>{r['actor']}</b> [{r['perm']}] ⬅️ {r['decision']}" for r in rows] or ["<i>خالی</i>"])
    nav = ([{"text": "⬅️", "callback_data": f"uac:logs:{page-1}"}] if page > 1 else []) + [{"text": "➡️", "callback_data": f"uac:logs:{page+1}"}]
    return "\n".join(lines), {"inline_keyboard": [nav, [{"text": "🏠 خانه", "callback_data": "uac:menu:home"}]]}


def render_teams_hub():
    txt = "👥 <b>[مدیریت تیم‌ها، ایجنت‌ها و بات‌ها]</b>\n<i>یکی از تیم‌ها یا بخش تیم‌کشی بات‌ها را انتخاب کنید:</i>"
    kb = {"inline_keyboard": [
        [{"text": "🏛️ مستقل", "callback_data": "uac:team:indep"}, {"text": "🧠 موسز", "callback_data": "uac:team:muss"}, {"text": "⚡ نالز", "callback_data": "uac:team:nuls"}],
        [{"text": "🏠 خانه", "callback_data": "uac:menu:home"}],
    ]}
    return txt, kb

def _find_agent_dir(ag: str):
    from pathlib import Path
    root = Path("/srv/bzrg/agents")
    for p in root.glob(f"*/{ag}"):
        if p.is_dir():
            return p
    return None

def render_agent_tools(ag: str, tk: str = "indep"):
    import json
    ad = _find_agent_dir(ag)
    lines = [f"🧰 <b>[ابزارها و دستورهای {ag}]</b>\n"]
    if not ad:
        lines.append("<i>این ایجنت ابزار ماژولار در agents/ ندارد (سرویس سیستمی یا هسته NullClaw است).</i>")
    else:
        uif = ad / "UI.json"
        if uif.exists():
            ui = json.loads(uif.read_text(encoding="utf-8"))
            lines.append(f"📌 <b>عنوان:</b> {ui.get('title', ag)} | <b>منو:</b> <code>/{ui.get('menu_cmd', '-')}</code>")
            cmds = ui.get("commands", {})
            if cmds:
                lines.append("\n<b>دستورهای مستقیم:</b>")
                for c_name, c_info in cmds.items():
                    lines.append(f"• <code>/{c_name}</code> ← {c_info.get('desc', '-')} (ابزار: <code>{c_info.get('tool', '-')}</code>)")
        tidx = ad / "TOOLS_INDEX.json"
        if tidx.exists():
            ti = json.loads(tidx.read_text(encoding="utf-8"))
            lines.append("\n<b>ابزارهای ثبت‌شده:</b> " + ", ".join(f"<code>{t}</code>" for t in ti.get("tools", [])))
    kb = {"inline_keyboard": [
        [{"text": "⬅️ بازگشت به ایجنت", "callback_data": f"uac:ag:{ag}:{tk}"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}]
    ]}
    return "\n".join(lines), kb

def render_agent_notifs(ag: str, tk: str = "indep"):
    conn = get_db()
    rows = conn.execute("SELECT category, title, status, ts FROM notifications WHERE agent=? ORDER BY ts DESC LIMIT 8", (ag,)).fetchall()
    conn.close()
    lines = [f"📊 <b>[نوتیف‌ها و گزارش‌های {ag}]</b>\n"]
    if not rows:
        lines.append("<i>هیچ نوتیف یا گزارشی برای این ایجنت ثبت نشده است.</i>")
    else:
        for r in rows:
            lines.append(f"• <code>{str(r['ts'])[5:16]}</code> [{r['category']}/{r['status']}] {r['title']}")
    kb = {"inline_keyboard": [
        [{"text": "⬅️ بازگشت به ایجنت", "callback_data": f"uac:ag:{ag}:{tk}"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}]
    ]}
    return "\n".join(lines), kb

def render_agent_history(ag: str, tk: str = "indep"):
    import json
    from pathlib import Path
    cs_p = Path("/srv/bzrg/teams/atsh/history/chat_sessions.json")
    lines = [f"💬 <b>[هیستوری مکالمه {ag}]</b>\n"]
    found = []
    if cs_p.exists():
        try:
            data = json.loads(cs_p.read_text(encoding="utf-8"))
            for sid, info in (data.items() if isinstance(data, dict) else []):
                if isinstance(info, dict) and (ag in str(info.get("agent", "")) or ag in str(info.get("bot", ""))):
                    found.append((sid, info))
        except Exception:
            pass
    if not found:
        lines.append("<i>هیستوری ثبت‌شده‌ای برای این ایجنت یافت نشد.</i>")
    else:
        for sid, info in found[-6:]:
            lines.append(f"• <code>{sid}</code> | {info.get('title', '-')[:40]}")
    kb = {"inline_keyboard": [
        [{"text": "⬅️ بازگشت به ایجنت", "callback_data": f"uac:ag:{ag}:{tk}"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}]
    ]}
    return "\n".join(lines), kb

def _bot_svc_name(bot_name: str) -> str:
    from .bot_profile_sync import get_bot_profile
    prof = get_bot_profile(bot_name)
    if prof and prof.get("service"):
        return prof["service"]
    if bot_name == "uac-bot":
        return "bzrg-uac"
    return f"ccil-{bot_name}"

def render_bots_list():
    import json, subprocess
    from pathlib import Path
    from .bot_profile_sync import load_bot_profiles, read_bot_token
    lines = ["🤖 <b>[تیم‌کشی و ارنج‌بندی ۷ بات تلگرام]</b>\n"]
    btns = []
    for prof in load_bot_profiles():
        bname = prof["bot"]
        svc = prof["service"]
        st = subprocess.run(["systemctl", "is-active", svc], capture_output=True, text=True).stdout.strip()
        icon = "🟢" if st == "active" else "🔴"
        tok_ok = "✅" if read_bot_token(prof) else "⚠️"
        rp = Path("/srv/bzrg/bots") / bname / "roster.json"
        if rp.exists():
            r = json.loads(rp.read_text(encoding="utf-8"))
            ags = ", ".join(r.get("agents", [])) or r.get("team", "-")
        else:
            ags = prof.get("label", bname)
        lines.append(f"{icon} <b>{bname}</b> ({tok_ok} <code>{st}</code>) ← {ags}")
        btns.append([{"text": f"{icon} {prof.get('label', bname)}", "callback_data": f"uac:bot:{bname}"}])
    btns.append([{"text": "⬅️ تیم‌ها", "callback_data": "uac:teams:home"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}])
    return "\n".join(lines), {"inline_keyboard": btns}

def render_bot_detail(bot_name: str, notice: str = "", origin: str = "bots"):
    import json, subprocess
    from pathlib import Path
    bd = Path("/srv/bzrg/bots") / bot_name
    rp = bd / "roster.json"
    svc = _bot_svc_name(bot_name)
    st = subprocess.run(["systemctl", "is-active", svc], capture_output=True, text=True).stdout.strip()
    icon = "🟢" if st == "active" else "🔴"
    from .bot_profile_sync import get_bot_profile, read_bot_token
    _prof = get_bot_profile(bot_name)
    has_tok = bool(read_bot_token(_prof)) if _prof else ((bd / ".env").exists() or bot_name == "uac-bot")
    lines = []
    if notice:
        lines.append(f"ℹ️ {notice}\n")
    lines.append(f"🤖 <b>[{bot_name}]</b> | وضعیت: {icon} <code>{st}</code> | توکن: {'✅ ثبت‌شده' if has_tok else '⚠️ تنظیم‌نشده'}\n")
    if rp.exists():
        r = json.loads(rp.read_text(encoding="utf-8"))
        ags = r.get("agents", [])
        lines.append("<b>ایجنت‌های متصل و دستورها:</b>")
        for ag_ref in ags:
            uif = Path("/srv/bzrg/agents") / ag_ref / "UI.json"
            if uif.exists():
                ui = json.loads(uif.read_text(encoding="utf-8"))
                cmds = ", ".join(f"<code>/{c}</code>" for c in ui.get("commands", {}).keys()) or "-"
                lines.append(f"• <b>{ag_ref}</b> ({ui.get('title', '')}): {cmds}")
            else:
                lines.append(f"• <b>{ag_ref}</b>")
    logs = subprocess.run(["journalctl", "-u", svc, "-n", "4", "--no-pager", "-o", "cat"], capture_output=True, text=True).stdout.strip()
    if logs:
        lines.append("\n<b>آخرین لاگ سرویس:</b>\n<code>" + logs[-350:].replace("<", "&lt;").replace(">", "&gt;") + "</code>")

    ctl_row = [{"text": "🔄 Restart", "callback_data": f"uac:botctl:{bot_name}:restart"}]
    if bot_name != "uac-bot":
        ctl_row.insert(0, {"text": "▶️ Start", "callback_data": f"uac:botctl:{bot_name}:start"})
        ctl_row.append({"text": "⏹️ Stop", "callback_data": f"uac:botctl:{bot_name}:stop"})
    else:
        ctl_row.append({"text": "📊 Status", "callback_data": f"uac:bot:{bot_name}"})

    kb = {"inline_keyboard": [
        ctl_row,
        [{"text": "🧩 ایجنت‌ها", "callback_data": f"uac:botag:{bot_name}"}, {"text": "🔄 سینک", "callback_data": f"uac:bot_sync:{bot_name}"}] + ([{"text": "🔗 ست وب‌هوک", "callback_data": f"uac:bot_wh:{bot_name}:{origin}"}] if bot_name == "daily-bot" else []),
        [{"text": "🔑 مخزن", "callback_data": f"uac:vlt:cat:tg:bot_{bot_name}"}, {"text": "⬅️ بازگشت", "callback_data": ("uac:vlt:cat:tg" if origin == "vlt_tg" else ("uac:vlt:daily_cfg" if origin == "dcfg" else ("uac:pub:home" if origin == "pub" else "uac:bots:list")))}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}],
    ]}
    return "\n".join(lines), kb

def render_bot_agents_arrange(bot_name: str):
    import json
    from pathlib import Path
    rp = Path("/srv/bzrg/bots") / bot_name / "roster.json"
    cur = json.loads(rp.read_text(encoding="utf-8")).get("agents", []) if rp.exists() else []
    all_ags = [str(uif.parent.relative_to("/srv/bzrg/agents")) for uif in sorted(Path("/srv/bzrg/agents").rglob("UI.json"))]
    lines = [
        f"🧩 <b>[ارنج‌بندی ایجنت‌های {bot_name}]</b>",
        "<i>روی هر ایجنت بزنید تا به منوی این بات اضافه یا از آن حذف شود:</i>\n",
        f"فعال فعلی ({len(cur)}): " + (", ".join(f"<code>{a}</code>" for a in cur) or "هیچ‌کدام")
    ]
    btns = []
    for ag_ref in all_ags:
        dept, ag = ag_ref.split("/", 1)
        mark = "✅" if ag_ref in cur else "➕"
        btns.append([{"text": f"{mark} {ag_ref}", "callback_data": f"uac:botagtog:{bot_name}:{dept}:{ag}"}])
    btns.append([{"text": "⬅️ بازگشت به بات", "callback_data": f"uac:bot:{bot_name}"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}])
    return "\n".join(lines), {"inline_keyboard": btns}

def toggle_bot_agent(bot_name: str, dept: str, ag: str):
    import json, os
    from pathlib import Path
    rp = Path("/srv/bzrg/bots") / bot_name / "roster.json"
    d = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {"bot": bot_name, "agents": []}
    ags = list(d.get("agents", []))
    ref = f"{dept}/{ag}"
    if ref in ags:
        ags.remove(ref)
    else:
        ags.append(ref)
    d["agents"] = ags
    tmp = rp.with_name(f".roster.json.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, rp)


def render_pub_panel(notice: str = ""):
    import json, subprocess, urllib.request
    reg_st = subprocess.run(["systemctl", "is-active", "bzrg-user-registry"], capture_output=True, text=True).stdout.strip() == "active"
    adm_st = subprocess.run(["systemctl", "is-active", "bzrg-adminbot"], capture_output=True, text=True).stdout.strip()
    pub_st = subprocess.run(["systemctl", "is-active", "ccil-publicbot"], capture_output=True, text=True).stdout.strip()
    stats = {}
    pending = []
    if reg_st:
        try:
            from .vault_manager import get_pub_secret
            _rt = get_pub_secret("pub_registry_token")
            _hdrs = {"X-Internal-Token": _rt}
            with urllib.request.urlopen(urllib.request.Request("http://127.0.77.1:7040/stats", headers=_hdrs), timeout=2) as r:
                stats = json.loads(r.read().decode())
            with urllib.request.urlopen(urllib.request.Request("http://127.0.77.1:7040/pending", headers=_hdrs), timeout=2) as r:
                pending = json.loads(r.read().decode()).get("pending", [])
        except Exception:
            pass

    lines = ["🌐 <b>[مدیریت بات‌های عمومی و نشر (بتا)]</b>"]
    if notice:
        lines.append(f"<i>{notice}</i>")
    lines.append(f"• 🗄️ <b>User Registry (7040):</b> {'🟢 فعال' if reg_st else '🔴 متوقف'}")
    lines.append(f"• 🤖 <b>admin-bot:</b> <code>{adm_st or 'نصب‌نشده'}</code> | <b>public-bot:</b> <code>{pub_st or 'نصب‌نشده'}</code>")
    if stats:
        lines.append(
            f"• 👥 <b>کاربران:</b> ✅ {stats.get('active', 0)} فعال | ⏳ {stats.get('pending', 0)} منتظر | 🚫 {stats.get('blocked', 0)} بلاک | 📊 مصرف امروز: {stats.get('quota_used_today', 0)}"
        )
    btns = []
    for u in pending[:5]:
        uid = u["tg_id"]
        unm = u.get("username") or u.get("first_name") or str(uid)
        btns.append([
            {"text": f"✅ تایید {unm}", "callback_data": f"uac:pub:app:{uid}"},
            {"text": f"❌ رد {uid}", "callback_data": f"uac:pub:rej:{uid}"},
            {"text": "🚫", "callback_data": f"uac:pub:blk:{uid}"},
        ])
    btns.append([
        {"text": "🔑 تنظیم توکن‌ها", "callback_data": "uac:vlt:cat:pub"},
        {"text": "⏱ تایید خودکار الان", "callback_data": "uac:pub:autotick"},
        {"text": "🔗 ثبت Webhookها", "callback_data": "uac:pub:setwh"},
    ])
    btns.append([
        {"text": "🔄 رفرش", "callback_data": "uac:pub:home"},
        {"text": "🏠 خانه", "callback_data": "uac:menu:home"},
    ])
    return "\n".join(lines), {"inline_keyboard": btns}
