import sys as _uac_sys
_uac_sys.path.insert(0, '/srv/bzrg/pyvd')
from session_hub import get_or_create_session, append_message, close_session_and_report, export_session_all_formats, pop_tg_msg_ids_for_cleanup, rename_session
from pathlib import Path

import json, re, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, "/srv/bzrg/pyvd")
from shared.brain import enqueue_to_muse, run_conscious_agent
from .chat_session_mgr import record_tg_message
from .vault_mgr import render_vault_home, render_vault_channel, rotate_r9_key, rotate_adapter_key, regenerate_mcp_channel
from .vault_manager import get_pub_secret, create_next_channel, rotate_channel_token, delete_channel, _load_vault, rotate_swp_account_token, update_bot_token, get_bot_token_by_name, set_pub_secret, generate_pub_webhook_secret, PUB_SECRET_KEYS, render_vault_home as render_vault_home_mcp, render_daily_bot_settings, render_vault_key_detail, render_pub_ren_menu, set_pub_meta_label, get_pub_secret, PUB_SECRET_KEYS as _PUB_KEYS
from .notif_center import render_notif_center, render_notif_dav_answer, render_notif_detail as render_notif_detail_v2
from .battery_tehran import TEHRAN_TZ, render_channels, set_active_channel, get_battery_report, get_active_shift, set_active_shift, provision_channel
from .db import get_db, get_agent_brain, set_agent_brain
from .dbg_mgr import add_protected_path, log_dbg_event, set_dbg_mode, set_project_scope
from .debugger import debug_kb, inspect_target, read_service_logs, render_dbg_history, run_selftest, sys_overview
from .logs_mgr import delete_log_page_range, export_logs_html, render_log_detail, render_logs
from .tg_client import ADMIN_ID, tg_call, tg_send_document
from .swp_runner import run_swp_cycle
from .tg_card import handle_callback as handle_decision_cb
from .ui_views import render_agent_detail, render_agent_history, render_agent_notifs, render_agent_tools, render_bot_agents_arrange, render_bot_detail, render_bots_list, toggle_bot_agent, _bot_svc_name, render_home, render_notification_detail, render_notifications, render_swp_panel, render_swp_orphans, render_swp_query_results, render_team, render_teams_hub, render_pub_panel

UI_STATE_FILE = Path("/srv/bzrg/teams/atsh/uac/compiled/ui_state.json")

def _set_ui_state(mode: str = ""):
    UI_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    UI_STATE_FILE.write_text(json.dumps({"awaiting": mode}), encoding="utf-8")

def _get_ui_state() -> str:
    if UI_STATE_FILE.exists():
        try:
            return json.loads(UI_STATE_FILE.read_text(encoding="utf-8")).get("awaiting", "")
        except Exception:
            pass
    return ""

def _get_swp_kv(k: str, default: str = "") -> str:
    try:
        if "/srv/bzrg/teams/atsh/swp/funcs" not in sys.path:
            sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
        from swp_ledger import get_swp_db
        conn = get_swp_db()
        row = conn.execute("SELECT v FROM runtime_kv WHERE k=?", (k,)).fetchone()
        conn.close()
        return (row[0] if row and row[0] else default).strip()
    except Exception:
        return default

def _build_inline_results(iq_query: str) -> list:
    prefix = _get_swp_kv("swp_inline_prefix", "swp:")
    q_raw = (iq_query or "").strip()
    if not q_raw.startswith(prefix):
        return [{
            "type": "article",
            "id": "swp_help",
            "title": "راهنمای جستجوی فایل‌های SWP",
            "description": f"برای جستجو با پیشوند {prefix} بنویسید (مثال: {prefix} loc:drive یا {prefix} codr)",
            "input_message_content": {
                "message_text": f"🔍 برای جستجوی فایل‌های SWP از پیشوند <code>{prefix}</code> استفاده کنید.\nمثال: <code>{prefix} loc:drive</code>",
                "parse_mode": "HTML",
            },
        }]
    q = q_raw[len(prefix):].strip()
    if "/srv/bzrg/teams/atsh/swp/funcs" not in sys.path:
        sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
    from swp_ledger import query_cards
    cards = query_cards(query=q, limit=5)
    if not cards:
        return [{
            "type": "article",
            "id": "swp_empty",
            "title": "یافت نشد",
            "description": f"هیچ فایلی برای «{q}» پیدا نشد.",
            "input_message_content": {"message_text": f"🔍 نتیجه‌ای برای <code>{q}</code> یافت نشد.", "parse_mode": "HTML"},
        }]
    results = []
    for i, c in enumerate(cards):
        fname = Path(c["path"]).name
        loc = c.get("current_location") or "local"
        durl = c.get("dest_url") or ""
        art = {
            "type": "article",
            "id": c["file_id"],
            "title": fname,
            "description": f"{c['category']} | {loc}",
            "input_message_content": {
                "message_text": f"📄 <b>{fname}</b>\nدسته: <code>{c['category']}</code> | مکان: <code>{loc}</code>\nمسیر: <code>{c['path']}</code>" + (f"\nلینک: {durl}" if durl else ""),
                "parse_mode": "HTML",
            },
        }
        if durl.startswith("http"):
            art["url"] = durl
        if (c.get("dest_msg_id") or "").strip().isdigit():
            art["reply_markup"] = {
                "inline_keyboard": [[{"text": "📥 کپی مستقیم در این چت", "callback_data": f"swp_cp:{c['file_id']}"}]]
            }
        results.append(art)
    return results

def _swp_retry(fn):
    import sqlite3 as _sq, time as _tm
    for _i in range(3):
        try:
            return fn()
        except _sq.OperationalError as _e:
            if _i == 2 or ('locked' not in str(_e).lower() and 'busy' not in str(_e).lower()):
                raise
            _tm.sleep(0.5)

def handle_webhook(body: dict):
    if "inline_query" in body:
        iq = body["inline_query"]
        res_iq = _build_inline_results(iq.get("query", ""))
        tg_call("answerInlineQuery", {"inline_query_id": iq.get("id"), "results": res_iq, "cache_time": 5, "is_personal": True})
        return
    if "callback_query" in body:
        cb = body["callback_query"]
        cid = (cb.get("message") or {}).get("chat", {}).get("id")
        mid = (cb.get("message") or {}).get("message_id")
        p = (cb.get("data", "") + "::::::").split(":")
        if p[0] == "swp_cp":
            from_uid = (cb.get("from") or {}).get("id")
            if from_uid != ADMIN_ID:
                tg_call("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": "⛔️ فقط مدیر مجاز است.", "show_alert": True})
                return
            if not cid:
                tg_call("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": "⚠️ برای کپی مستقیم از /fetch استفاده کنید.", "show_alert": True})
                return
            if "/srv/bzrg/teams/atsh/swp/funcs" not in sys.path:
                sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
            import tg_storage
            cp_res = tg_storage.copy_card_to_chat(cid, p[1])
            msg_cb = "✅ فایل از انبار کپی شد" if cp_res.get("ok") else f"❌ خطا: {cp_res.get('error', '')}"[:180]
            tg_call("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": msg_cb})
            return
        tg_call("answerCallbackQuery", {"callback_query_id": cb.get("id")})
        if cid == ADMIN_ID and p[0] == "ses":
            act = p[1] if len(p) > 1 else ""
            sid = p[2] if len(p) > 2 else ""
            if act == "pdf":
                ex = export_session_all_formats(sid)
                fp = ex.get("pdf") or ex.get("md")
                if fp and Path(fp).exists():
                    tg_send_document(cid, fp, f"📄 آرشیو نشست UAC /s_{sid}")
            elif act == "raw":
                ex = export_session_all_formats(sid)
                for k_ext in ("md", "json"):
                    fp = ex.get(k_ext)
                    if fp and Path(fp).exists():
                        tg_send_document(cid, fp, f"📦 فایل {k_ext.upper()} نشست /s_{sid}")
            elif act == "clean":
                mids = pop_tg_msg_ids_for_cleanup(sid)
                for m_del in mids:
                    tg_call("deleteMessage", {"chat_id": cid, "message_id": m_del})
                tg_call("sendMessage", {"chat_id": cid, "text": f"🧹 صفحه چت UAC برای نشست <code>/s_{sid}</code> پاکسازی شد (تاریخچه سرور محفوظ است).", "parse_mode": "HTML"})
            elif act == "ren":
                _set_ui_state(f"ses_ren:{sid}")
                tg_call("sendMessage", {"chat_id": cid, "text": f"✏️ عنوان جدید نشست <code>/s_{sid}</code> را بفرستید:", "parse_mode": "HTML"})
            return
        elif cid == ADMIN_ID and p[0] == "uac":
            _set_ui_state("")
            if p[1] == "menu":
                t, kb = render_channels() if p[2] == "channels" else render_home()
            elif p[1] == "teams":
                t, kb = render_teams_hub()
            elif p[1] == "bots":
                t, kb = render_bots_list()
            elif p[1] == "bot_sync_all":
                from .bot_profile_sync import sync_all_7_bots
                res = sync_all_7_bots()
                ok_c = sum(1 for r in res if r.get("ok"))
                t, kb = render_bots_list()
                t = f"🔄 همگام‌سازی پروفایل و کامندهای تلگرام: <b>{ok_c}/{len(res)}</b> بات موفق ✅\n\n" + t
            elif p[1] == "bot_sync" and len(p) > 2:
                from .bot_profile_sync import sync_telegram_bot_profile
                r = sync_telegram_bot_profile(p[2])
                note = "✅ پروفایل و کامندهای تلگرام همگام شد." if r.get("ok") else f"⚠️ خطا در سینک: {r}"
                t, kb = render_bot_detail(p[2], notice=note)
            elif p[1] == "bot_wh" and len(p) > 2:
                import urllib.request as _ur
                orig = p[3] if len(p) > 3 else "bots"
                reg_d = json.loads(Path("/srv/bzrg/pyvd/bots_core/registry.json").read_text(encoding="utf-8")).get("daily-bot", {})
                bt = get_pub_secret(reg_d.get("bot_token_key", "pub_admin_bot_token"))
                ws = get_pub_secret(reg_d.get("webhook_secret_key", "pub_public_webhook_secret"))
                sbt = get_pub_secret(reg_d.get("storage_bot_token_key", "pub_storage_bot_token"))
                sws = get_pub_secret(reg_d.get("storage_webhook_secret_key", "pub_storage_webhook_secret"))
                msgs = []
                for lbl, tok, url, sec in [("daily-bot", bt, "https://0m.ykno.ir/public-bot/", ws), ("سپ‌بان", sbt, "https://0m.ykno.ir/storage-bot/", sws)]:
                    if tok:
                        req_w = _ur.Request(f"https://api.telegram.org/bot{tok}/setWebhook", data=json.dumps({"url": url, "secret_token": sec}).encode(), headers={"Content-Type": "application/json"}, method="POST")
                        with _ur.urlopen(req_w, timeout=8) as rw:
                            ok_w = json.loads(rw.read().decode()).get("ok")
                        msgs.append(f"{lbl}: {'✅' if ok_w else '❌'}")
                t, kb = render_bot_detail(p[2], notice="🔗 ست وب‌هوک | " + " / ".join(msgs), origin=orig)
            elif p[1] == "bot" and p[2]:
                orig = p[3] if len(p) > 3 and p[3] else "bots"
                t, kb = render_bot_detail(p[2], origin=orig)
            elif p[1] == "botag" and p[2]:
                t, kb = render_bot_agents_arrange(p[2])
            elif p[1] == "botagtog" and p[2] and p[3] and p[4]:
                toggle_bot_agent(p[2], p[3], p[4])
                t, kb = render_bot_agents_arrange(p[2])
            elif p[1] == "botctl" and p[2] and p[3]:
                import subprocess as _sp
                act = p[3] if p[3] in ("start", "stop", "restart") else "status"
                svc = _bot_svc_name(p[2])
                if p[2] == "uac-bot" and act == "stop":
                    t, kb = render_bot_detail(p[2], notice="⛔ توقف UAC از داخل منو مجاز نیست."); tg_call("editMessageText", {"chat_id": cid, "message_id": mid, "text": t, "parse_mode": "HTML", "reply_markup": kb}); return
                r_ctl = _sp.run(["systemctl", act, svc], capture_output=True, text=True, timeout=15)
                note = f"دستور {act} برای {p[2]} اجرا شد." if r_ctl.returncode == 0 else f"خطا: {r_ctl.stderr[:120]}"
                t, kb = render_bot_detail(p[2], notice=note)
            elif p[1] == "agtools" and p[2]:
                t, kb = render_agent_tools(p[2], p[3] or "indep")
            elif p[1] == "agnotif" and p[2]:
                t, kb = render_agent_notifs(p[2], p[3] or "indep")
            elif p[1] == "aghist" and p[2]:
                t, kb = render_agent_history(p[2], p[3] or "indep")
            elif p[1] == "ret_cyc" and len(p) > 4:
                from .retention_engine import cycle_retention
                cycle_retention(p[2], p[3])
                t, kb = render_team(p[4])
            elif p[1] == "team" and p[2]:
                t, kb = render_team(p[2])
            elif p[1] == "brain" and p[2]:
                cur_b = get_agent_brain(p[2])
                set_agent_brain(p[2], "mcpv" if cur_b == "9router" else "9router")
                t, kb = render_agent_detail(p[2], p[3] or "indep")
            elif p[1] == "ag" and p[2]:
                t, kb = render_agent_detail(p[2], p[3] or "indep")
            elif p[1] == "tog" and p[2] and p[3]:
                conn = get_db()
                cur = conn.execute("SELECT state FROM agent_perms WHERE agent=? AND perm=?", (p[2], p[3])).fetchone()
                conn.execute("UPDATE agent_perms SET state=? WHERE agent=? AND perm=?", (((cur["state"] if cur else 0) + 1) % 4, p[2], p[3]))
                conn.commit(); conn.close()
                t, kb = render_agent_detail(p[2], p[4] or "indep")
            elif p[1] == "set" and p[2] and p[3] and p[4].isdigit():
                conn = get_db()
                conn.execute("UPDATE agent_perms SET state=? WHERE agent=? AND perm=?", (int(p[4]), p[2], p[3]))
                conn.commit(); conn.close()
                t, kb = render_agent_detail(p[2], p[5] or "indep")
            elif p[1] == "noop":
                return
            elif p[1] == "ch" and p[2]:
                set_active_channel(p[2])
                t, kb = render_channels()
            elif p[1] == "probe":
                conn = get_db()
                conn.execute("UPDATE channel_battery SET last_probe=? WHERE connected=1", (datetime.now(TEHRAN_TZ).strftime("%H:%M"),))
                conn.commit(); conn.close()
                t, kb = render_channels()
            elif p[1] == "swp":
                act = p[2] if len(p) > 2 else "home"
                if act == "orphans":
                    pg = int(p[3]) if len(p) > 3 and p[3].isdigit() else 1
                    t, kb = render_swp_orphans(page=pg)
                elif act in ("orp_reg", "orp_del", "orp_qur", "orp_cls_ok") and len(p) > 3 and p[3].isdigit():
                    import json as _json
                    if "/srv/bzrg/teams/atsh/swp" not in sys.path:
                        sys.path.insert(0, "/srv/bzrg/teams/atsh/swp")
                    if "/srv/bzrg/teams/atsh/swp/funcs" not in sys.path:
                        sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
                    from swp_orphan_scan import safe_delete_orphan, quarantine_orphan, scan_orphans
                    from swp_ledger import register_file, record_class_correction
                    idx = int(p[3])
                    cache_p = Path("/srv/bzrg/teams/atsh/swp/compiled/last_orphans.json")
                    items = _json.loads(cache_p.read_text(encoding="utf-8")) if cache_p.exists() else scan_orphans().get("top10", [])
                    if 0 <= idx < len(items):
                        fpath = items[idx]["path"]
                        if act == "orp_reg":
                            res_r = _swp_retry(lambda: register_file("uac_admin", fpath, "archive", "ثبت دستی از پنل بی‌شناسنامه", meta={"source_refs": ["orphan_scan"]}))
                            fid = (res_r.get("card") or {}).get("file_id")
                            note = f"ℹ️ قبلاً ثبت/به‌روز شد: {fid}" if res_r.get("already_registered") else f"✅ ثبت شد: {fid}"
                        elif act == "orp_cls_ok":
                            pat = items[idx].get("pattern", "")
                            pcat = items[idx].get("proposed_category", "other")
                            cr = _swp_retry(lambda: record_class_correction(pat, pcat, reason="تایید از پنل"))
                            _swp_retry(lambda: register_file("uac_admin", fpath, "keep", f"تایید دسته {pcat}", meta={"category": pcat, "proposed_category": pcat, "auto_classified": cr.get("auto_classified", False)}))
                            note = f"✅ دسته <b>{pcat}</b> ثبت شد (hits={cr.get('hits')})."
                        elif act == "orp_del":
                            res_d = _swp_retry(lambda: safe_delete_orphan(fpath))
                            note = f"🗑️ حذف امن انجام شد: {fpath}" if res_d.get("ok") else f"⚠️ خطا در حذف امن: {res_d.get('error')}"
                        else:
                            res_q = _swp_retry(lambda: quarantine_orphan(fpath))
                            note = f"☣️ به قرنطینه منتقل شد: {res_q.get('quarantine_path')}" if res_q.get("ok") else f"⚠️ خطا در قرنطینه: {res_q.get('error')}"
                    else:
                        note = "⚠️ فایل در لیست کش یافت نشد."
                    t, kb = render_swp_orphans(notice=note, page=(2 if idx >= 5 else 1))
                elif act == "rev_ok" and len(p) > 4:
                    if "/srv/bzrg/teams/atsh/swp" not in sys.path:
                        sys.path.insert(0, "/srv/bzrg/teams/atsh/swp")
                    from swp_weekly_review import execute_group_destination
                    cat, dest = p[3], p[4]
                    res_rv = execute_group_destination(cat, dest, decided_by="admin")
                    note = f"✅ دسته {cat} به {dest} منتقل شد (موفق: {res_rv.get('done')}, خطا: {res_rv.get('errors')})."
                    t, kb = render_swp_panel(note)
                elif act == "rev_skip" and len(p) > 3:
                    t, kb = render_swp_panel(f"⏭️ دسته {p[3]} رد شد و در حالت pending باقی ماند.")
                elif act == "janitor_dry":
                    if "/srv/bzrg/teams/atsh/swp" not in sys.path:
                        sys.path.insert(0, "/srv/bzrg/teams/atsh/swp")
                    from swp_janitor import run_janitor
                    jres = run_janitor(apply_changes=False)
                    note = f"🧽 گزارش آزمایشی جاروب‌گر: بکاپ={len(jres.get('backups', []))} | موقت={len(jres.get('temp_24h', []))} | قرنطینه={len(jres.get('orphan_quarantine', []))} | دیسک={jres.get('disk_used_pct')}%"
                    t, kb = render_swp_panel(note)
                elif act == "janitor_confirm":
                    if "/srv/bzrg/teams/atsh/swp" not in sys.path:
                        sys.path.insert(0, "/srv/bzrg/teams/atsh/swp")
                    if "/srv/bzrg/teams/atsh/swp/funcs" not in sys.path:
                        sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
                    from swp_ledger import get_swp_db
                    from swp_janitor import run_janitor
                    sconn = get_swp_db()
                    sconn.execute("INSERT INTO runtime_kv (k, v) VALUES ('janitor_first_run_confirmed', '1') ON CONFLICT(k) DO UPDATE SET v='1'")
                    sconn.commit(); sconn.close()
                    jres = run_janitor(apply_changes=True)
                    note = f"✅ اجرای واقعی جاروب‌گر تایید و انجام شد (دیسک: {jres.get('disk_used_pct')}%)."
                    t, kb = render_swp_panel(note)
                elif act == "query":
                    _set_ui_state("swp_query")
                    tg_call("sendMessage", {"chat_id": cid, "text": "🔍 <b>جستجوی شناسنامه فایل (SWP):</b>\nعبارت، دسته (مثل <code>doc</code>)، تگ یا هفته (مثل <code>2026-W50</code>) را بفرستید:", "parse_mode": "HTML"})
                    return
                else:
                    note = run_swp_cycle(act) if act in ("run", "sync", "run_hourly", "run_weekly") else ""
                    t, kb = render_swp_panel(note)
            elif p[1] == "notif":
                cat = p[2] if p[2] in ("all", "A", "P", "S", "I") else "all"
                pg = int(p[3]) if len(p) > 3 and p[3].isdigit() else 1
                t, kb = render_notif_center(cat, pg)
            elif p[1] == "ndav" and p[2]:
                t, kb = render_notif_dav_answer(p[2], p[3] if len(p) > 3 else "full")
            elif p[1] == "notifdet" and p[2]:
                cat = p[3] if p[3] in ("all", "approval", "info_report") else "all"
                pg = int(p[4]) if p[4].isdigit() else 1
                t, kb = render_notif_detail_v2(p[2])
            elif p[1] == "logs":
                dec = p[3] if len(p) > 3 and p[3] else "ALL"
                t, kb = render_logs(int(p[2]) if p[2].isdigit() else 1, decision=dec)
            elif p[1] == "logdet" and p[2].isdigit():
                t, kb = render_log_detail(int(p[2]), int(p[3]) if p[3].isdigit() else 1)
            elif p[1] == "logask":
                mode = p[2]
                _set_ui_state(mode)
                prompt = "🔢 <b>پرش به صفحه:</b>\nشماره صفحه مورد نظر را بفرستید (مثلاً <code>5</code>):" if mode == "jump" else "🗑️ <b>حذف بازه صفحات لاگ:</b>\nشماره صفحه شروع و پایان را بفرستید (مثلاً <code>2-5</code> یا فقط <code>3</code>):\n<i>(قبل از حذف، فایل بکاپ در صف بایگانی SWP ذخیره می‌شود)</i>"
                tg_call("sendMessage", {"chat_id": cid, "text": prompt, "parse_mode": "HTML"})
                return
            elif p[1] == "logexport":
                f_path, cnt = export_logs_html()
                tg_send_document(cid, f_path, f"📊 <b>گزارش جامع مجوزهای UAC</b>\nتعداد کل رکوردها: <b>{cnt}</b>\n📦 یک نسخه هم در پوشه تخلیه <code>SWP</code> ذخیره شد.")
                return
            elif p[1] == "dbgmode":
                set_dbg_mode(p[2])
                t, kb = sys_overview(), debug_kb()
            elif p[1] == "dbghist":
                t, kb = render_dbg_history(), debug_kb()
            elif p[1] == "dbgask":
                _set_ui_state(f"dbg_{p[2]}")
                msg_p = "📁 مسیر کامل پوشه پروژه را بفرستید (مثلاً <code>/srv/bzrg/teams/aabb/spokesperson</code>):" if p[2] == "scope" else "🔒 مسیر کامل پوشه یا فایل حساس را بفرستید (مثلاً <code>/srv/bzrg/teams/atsh/uac</code>):"
                tg_call("sendMessage", {"chat_id": cid, "text": msg_p, "parse_mode": "HTML"})
                return
            elif p[1] == "debug":
                t, kb = sys_overview(), debug_kb()
            elif p[1] == "selftest":
                t, kb = run_selftest(), {"inline_keyboard": [[{"text": "🔄 اجرای مجدد تست", "callback_data": "uac:selftest"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}]]}
            elif p[1] in ("approve", "reject") and p[2]:
                t = handle_decision_cb(cb.get("data", ""))
                kb = {"inline_keyboard": [[{"text": "🏠 خانه", "callback_data": "uac:menu:home"}]]}
            elif p[1] == "upg" and p[2] and p[3] and p[4].isdigit():
                st_val = int(p[4])
                conn = get_db()
                conn.execute("UPDATE agent_perms SET state=? WHERE agent=? AND perm=?", (st_val, p[2], p[3]))
                conn.commit(); conn.close()
                lbl_map = {1: "🟢 مجاز", 2: "🔵 پرسیدن", 3: "🟡 یادگیری"}
                t = f"✅ سطح دسترسی <code>{p[3]}</code> برای ایجنت <b>{p[2]}</b> به <b>{lbl_map.get(st_val, st_val)}</b> ارتقا یافت."
                kb = {"inline_keyboard": [[{"text": "🔧 مشاهده ماتریس ایجنت", "callback_data": f"uac:ag:{p[2]}:indep"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}]]}
            elif p[1] == "jit" and p[5]:
                act, ag, prm, rqid = p[2], p[3], p[4], p[5]
                conn = get_db()
                used = conn.execute("SELECT 1 FROM gate_logs WHERE decision='ASK_USED' AND reason=?", (rqid,)).fetchone()
                if used:
                    conn.close()
                    t = "⚠️ این کارت قبلاً استفاده شده است."
                else:
                    row = conn.execute("SELECT target FROM gate_logs WHERE reason=?", (rqid,)).fetchone()
                    tgt = row["target"] if row else "*"
                    cur = conn.execute("UPDATE gate_logs SET decision='ASK_USED' WHERE decision='ASK' AND reason=?", (rqid,))
                    if cur.rowcount == 0:
                        conn.execute("INSERT INTO gate_logs (ts, actor, channel, perm, target, decision, reason) VALUES (?, ?, 'jit', ?, ?, 'ASK_USED', ?)", (datetime.now(timezone.utc).isoformat(), ag, prm, tgt, rqid))
                    if act == "always":
                        conn.execute("INSERT INTO learned_patterns (agent, perm, pattern, ts) VALUES (?, ?, ?, ?)", (ag, prm, tgt, datetime.now(timezone.utc).isoformat()))
                        if prm != "protected":
                            conn.execute("UPDATE agent_perms SET state=1 WHERE agent=? AND perm=?", (ag, prm))
                    elif act == "once":
                        conn.execute("INSERT INTO gate_logs (ts, actor, channel, perm, target, decision, reason) VALUES (?, ?, 'jit', ?, ?, 'JIT_GRANTED', ?)", (datetime.now(timezone.utc).isoformat(), ag, prm, tgt, rqid))
                    conn.commit(); conn.close()
                    t = f"✅ مجوز <code>{prm}</code> برای <b>{ag}</b> ({'همیشه' if act=='always' else ('همین بار' if act=='once' else 'رد شد')}) ثبت شد."
                kb = {"inline_keyboard": [[{"text": "🏠 خانه", "callback_data": "uac:menu:home"}]]}
            elif p[1] == "vault":
                if len(p) > 2 and p[2] == "home":
                    t, kb = render_vault_home_mcp()
                elif len(p) > 3 and p[2] == "ch" and p[3]:
                    t, kb = render_vault_channel(p[3])
                elif len(p) > 2 and p[2] == "ask_r9":
                    _set_ui_state("ask_r9")
                    tg_call("sendMessage", {"chat_id": cid, "text": "🔑 کلید جدید 9Router را بفرستید:", "parse_mode": "HTML"})
                    return
                elif len(p) > 2 and p[2] == "rot_adp":
                    t = rotate_adapter_key()
                    kb = {"inline_keyboard": [[{"text": "🏠 خانه", "callback_data": "uac:menu:home"}]]}
                elif len(p) > 3 and p[2] == "prov" and p[3]:
                    provision_channel(p[3])
                    t, kb = render_vault_channel(p[3])
                elif len(p) > 3 and p[2] == "regen" and p[3]:
                    regenerate_mcp_channel(p[3])
                    t, kb = render_vault_channel(p[3])
                else:
                    t, kb = render_vault_home_mcp()
            elif p[1] == "vlt":
                if len(p) > 2 and p[2] == "new":
                    ch_new = create_next_channel()
                    t, kb = render_vault_home_mcp()
                    t = f"✅ کانال جدید <b>{ch_new}</b> ساخته شد.\n\n" + t
                elif len(p) > 3 and p[2] == "del" and p[3]:
                    ok_del = delete_channel(p[3])
                    t, kb = render_vault_home_mcp()
                    t = (f"🗑️ کانال <b>{p[3]}</b> حذف شد.\n\n" if ok_del else "⚠️ کانال پایه قابل حذف نیست.\n\n") + t
                elif len(p) > 3 and p[2] == "bot_ask" and p[3]:
                    _set_ui_state(f"bot_rot:{p[3]}")
                    tg_call("sendMessage", {
                        "chat_id": cid,
                        "text": f"🔑 توکن جدید BotFather برای <b>{p[3]}</b> را بفرستید:\n<i>(پیام شما پس از ثبت، فوراً از چت پاک می‌شود)</i>",
                        "parse_mode": "HTML"
                    })
                    return
                elif len(p) > 3 and p[2] == "swp_ask" and p[3]:
                    _set_ui_state(f"swp_rot:{p[3]}")
                    tg_call("sendMessage", {
                        "chat_id": cid,
                        "text": f"🔑 توکن جدید GitHub برای اکانت <b>{p[3]}</b> را بفرستید:\n<i>(پیام شما پس از ثبت در خزانه، فوراً برای امنیت از چت پاک می‌شود)</i>",
                        "parse_mode": "HTML"
                    })
                    return
                elif len(p) > 3 and p[2] == "pub_ask" and p[3] in PUB_SECRET_KEYS:
                    _set_ui_state(f"pub_rot:{p[3]}")
                    tg_call("sendMessage", {"chat_id": cid, "text": f"🔑 مقدار جدید برای <b>{PUB_SECRET_KEYS[p[3]]}</b> را بفرستید (پیام شما بلافاصله پاک می‌شود):", "parse_mode": "HTML"})
                    return
                elif len(p) > 3 and p[2] == "pub_sec" and p[3] in PUB_SECRET_KEYS:
                    generate_pub_webhook_secret(p[3])
                    t, kb = render_vault_home_mcp("pub")
                    t = f"🔄 Secret جدید برای <code>{p[3]}</code> ساخته و در خزانه ذخیره شد.\n\n" + t
                elif len(p) > 4 and p[2] == "ret_cyc":
                    from .retention_engine import cycle_retention
                    cr = cycle_retention(p[3], p[4])
                    t, kb = render_daily_bot_settings(notice=f"⚙️ {cr['field']} → {cr['value']}")
                elif len(p) > 2 and p[2] == "daily_cfg":
                    orig = p[3] if len(p) > 3 else ""
                    t, kb = render_daily_bot_settings(origin=orig)
                elif len(p) > 4 and p[2] == "dcfg":
                    reg_p = Path("/srv/bzrg/pyvd/bots_core/registry.json")
                    reg_d = json.loads(reg_p.read_text(encoding="utf-8")) if reg_p.exists() else {}
                    reg_d.setdefault("daily-bot", {})[p[3]] = p[4]
                    reg_p.write_text(json.dumps(reg_d, ensure_ascii=False, indent=2), encoding="utf-8")
                    t, kb = render_daily_bot_settings(notice=f"✅ ارجاع {p[3]} به {p[4]} تغییر یافت.")
                elif len(p) > 2 and p[2] == "pub_ren_menu":
                    orig = p[3] if len(p) > 3 else ""
                    t, kb = render_pub_ren_menu(origin=orig)
                elif len(p) > 3 and p[2] == "pub_ren" and p[3] in _PUB_KEYS:
                    _set_ui_state(f"pub_ren:{p[3]}")
                    tg_call("sendMessage", {"chat_id": cid, "text": f"✏️ نام جدید برای کلید را بفرستید:", "parse_mode": "HTML"})
                    return
                elif len(p) > 4 and p[2] == "kdet":
                    orig = p[5] if len(p) > 5 else ""
                    t, kb = render_vault_key_detail(p[3], p[4], origin=orig)
                elif len(p) > 3 and p[2] == "cat" and p[3]:
                    orig = p[4] if len(p) > 4 else ""
                    t, kb = render_vault_home_mcp(p[3], origin=orig)
                elif len(p) > 3 and p[2] == "show" and p[3]:
                    info = _load_vault().get("channels", {}).get(p[3], {})
                    clean_u = str(info.get("url", ""))
                    t = f"📋 <b>آدرس کانال {p[3]} (بدون توکن در چت):</b>\n<code>{clean_u}</code>\n<i>توکن در خزانه امن نگهداری می‌شود.</i>"
                    kb = {"inline_keyboard": [[{"text": "⬅️ بازگشت به MCPv", "callback_data": "uac:vlt:cat:mcp"}]]}
                elif len(p) > 3 and p[2] == "showbot" and p[3]:
                    bt = get_bot_token_by_name(p[3])
                    masked = (bt[:6] + "..." + bt[-4:]) if bt and len(bt) > 12 else "UNSET"
                    t = f"📋 <b>وضعیت توکن {p[3]}:</b> <code>{masked}</code>\n<i>برای کپی امن، پیام موقت ارسال و پس از ۱۵ ثانیه حذف می‌شود.</i>"
                    kb = {"inline_keyboard": [[{"text": "⬅️ بازگشت به بات‌ها", "callback_data": "uac:vlt:cat:bots"}]]}
                    if bt:
                        _sr = tg_call("sendMessage", {"chat_id": cid, "text": f"🔑 <code>{bt}</code>", "parse_mode": "HTML"})
                        _smid = ((_sr or {}).get("result") or {}).get("message_id")
                        if _smid:
                            import threading as _th
                            _th.Timer(15.0, lambda m=_smid: tg_call("deleteMessage", {"chat_id": cid, "message_id": m})).start()
                elif len(p) > 3 and p[2] == "askrot" and p[3]:
                    t = f"⚠️ <b>تأیید Rotate توکن</b>\nآیا مطمئنید توکن کانال <code>{p[3]}</code> تغییر کند؟ توکن قبلی بلافاصله از کار می‌افتد."
                    kb = {"inline_keyboard": [
                        [{"text": "✅ بله، Rotate کن", "callback_data": f"uac:vlt:rot:{p[3]}"}, {"text": "❌ انصراف", "callback_data": "uac:vlt:cat:mcp"}]
                    ]}
                elif len(p) > 3 and p[2] == "askdel" and p[3]:
                    t = f"⚠️ <b>تأیید حذف کانال</b>\nآیا مطمئنید کانال <code>{p[3]}</code> حذف شود؟"
                    kb = {"inline_keyboard": [
                        [{"text": "🗑️ بله، حذف شود", "callback_data": f"uac:vlt:del:{p[3]}"}, {"text": "❌ انصراف", "callback_data": "uac:vlt:cat:mcp"}]
                    ]}
                elif len(p) > 3 and p[2] == "rot" and p[3]:
                    rotate_channel_token(p[3])
                    t, kb = render_vault_home_mcp()
                    t = f"🔄 توکن کانال <b>{p[3]}</b> تجدید شد.\n\n" + t
                else:
                    t, kb = render_vault_home_mcp()
            elif p[1] == "bat":
                if len(p) > 3 and p[2] == "sel" and p[3]:
                    v_chs = _load_vault().get("channels", {})
                    if p[3] not in v_chs:
                        try:
                            import sys as _s
                            if "/srv/bzrg/pyvd/mcp-hub" not in _s.path:
                                _s.path.insert(0, "/srv/bzrg/pyvd/mcp-hub")
                            from battery_auditor import trigger_battery_audit
                            from shared.brain import enqueue_to_muse
                            sel_ch = p[3] if len(p) > 3 else ""
                            if sel_ch:
                                trigger_battery_audit([sel_ch])
                                enqueue_to_muse(f"system:{sel_ch}", 274004907, f"WAKEUP_PULSE:{sel_ch}")
                        except Exception:
                            pass
                        t, kb = render_channels()
                        t = f"⚠️ کانال <code>{p[3]}</code> در خزانه کلیدها وجود ندارد.\n\n" + t
                    elif not v_chs[p[3]].get("connected", False):
                        t, kb = render_channels()
                        t = f"🔒 کانال <code>{p[3]}</code> قفل است — هنوز به Muse متصل نشده است.\n\n" + t
                    else:
                        set_active_channel(p[3])
                        t, kb = render_channels()
                elif len(p) > 2 and p[2] == "audit":
                    import sys as _s
                    if "/srv/bzrg/pyvd/mcp-hub" not in _s.path:
                        _s.path.insert(0, "/srv/bzrg/pyvd/mcp-hub")
                    from battery_auditor import trigger_battery_audit
                    chs_sent = trigger_battery_audit()
                    t, kb = render_channels()
                    msg_note = f"📡 درخواست استعلام زنده باتری و توکن اضافه برای {', '.join(chs_sent)} در صف ثبت شد." if chs_sent else "⚠️ کانال متصلی یافت نشد."
                    t = msg_note + "\n\n" + t
                elif len(p) > 2 and p[2] == "next":
                    cur = get_active_shift()
                    nxt = "mcpv2" if "mcpv1" in cur else "mcpv1"
                    t, kb = render_channels()
                    t = f"⏭️ شیفت بعدی پیشنهادی: <code>{nxt}</code> (فعال: <code>{', '.join(cur) or 'هیچ‌کدام'}</code>)\n\n" + t
                elif len(p) > 2 and p[2] == "sleep":
                    set_active_shift([])
                    t, kb = render_channels()
                    t = "💤 تمام کانال‌ها در وضعیت خواب قرار گرفتند.\n\n" + t
                else:
                    t, kb = render_channels()
            elif p[1] == "pub":
                import json as _j, urllib.request as _ur
                act = p[2] if len(p) > 2 else "home"
                arg = p[3] if len(p) > 3 else ""
                note = ""
                try:
                    if act in ("app", "rej", "blk") and arg.lstrip("-").isdigit():
                        ep_map = {"app": "/approve", "rej": "/reject", "blk": "/block"}
                        req = _ur.Request(f"http://127.0.77.1:7040{ep_map[act]}", data=_j.dumps({"tg_id": int(arg)}).encode(), headers={"Content-Type": "application/json", "X-Internal-Token": get_pub_secret("pub_registry_token")}, method="POST")
                        _ur.urlopen(req, timeout=3).read()
                        note = f"عملیات {act} برای {arg} انجام شد."
                    elif act == "setwh":
                        res_msgs = []
                        for bname, tk, sk, path_u in [
                            ("public-bot", "pub_public_bot_token", "pub_public_webhook_secret", "https://0m.ykno.ir/public-bot/"),
                            ("admin-bot", "pub_admin_bot_token", "pub_admin_webhook_secret", "https://0m.ykno.ir/admin-bot/"),
                        ]:
                            bt = get_pub_secret(tk)
                            bs = get_pub_secret(sk)
                            if not bt:
                                res_msgs.append(f"{bname}: توکن ندارد")
                                continue
                            wreq = _ur.Request(
                                f"https://api.telegram.org/bot{bt}/setWebhook",
                                data=_j.dumps({"url": path_u, "secret_token": bs}).encode(),
                                headers={"Content-Type": "application/json"},
                                method="POST",
                            )
                            wr = _j.loads(_ur.urlopen(wreq, timeout=8).read().decode())
                            res_msgs.append(f"{bname}: {'OK' if wr.get('ok') else wr.get('description')}")
                        note = " | ".join(res_msgs)
                    elif act == "autotick":
                        req = _ur.Request("http://127.0.77.1:7040/auto-approve-tick", data=b"{}", headers={"Content-Type": "application/json", "X-Internal-Token": get_pub_secret("pub_registry_token")}, method="POST")
                        r = _j.loads(_ur.urlopen(req, timeout=3).read().decode())
                        note = f"تایید خودکار: {r.get('approved_count', 0)} کاربر فعال شد."
                except Exception as _pe:
                    note = f"خطا: {_pe}"
                t, kb = render_pub_panel(notice=note)
            elif p[1] == "home":
                t, kb = render_home()
            else:
                t, kb = render_home()
            tg_call("editMessageText", {"chat_id": cid, "message_id": mid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
        elif cid == ADMIN_ID and p[0] == "dav":
            from dav.funcs.tg_card import handle_callback as handle_dav_cb
            t, kb = handle_dav_cb(cb.get("data", ""))
            tg_call("editMessageText", {"chat_id": cid, "message_id": mid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
        return

    msg = body.get("message") or {}
    cid = (msg.get("chat") or {}).get("id")
    from_uid = (msg.get("from") or {}).get("id")
    mtxt = (msg.get("text") or "").strip()
    if cid and from_uid == ADMIN_ID and mtxt.startswith("/fetch"):
        cmd_h = mtxt.split()[0].split("@")[0].lower()
        if cmd_h == "/fetch":
            q_f = mtxt.split(None, 1)[1].strip() if len(mtxt.split(None, 1)) > 1 else ""
            if not q_f:
                tg_call("sendMessage", {"chat_id": cid, "text": "⚠️ فرمت: <code>/fetch &lt;عبارت یا topic:elmi&gt;</code>", "parse_mode": "HTML"})
                return
            if "/srv/bzrg/teams/atsh/swp/funcs" not in sys.path:
                sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
            import tg_storage
            fres = tg_storage.fetch_and_forward(cid, q_f, limit=5)
            if fres.get("count", 0) == 0:
                tg_call("sendMessage", {"chat_id": cid, "text": f"🔍 فایلی با «{q_f}» در انبار یافت نشد."})
            return
    if cid == ADMIN_ID and mtxt:
        awaiting = _get_ui_state()
        if awaiting.startswith("ses_ren:") and mtxt and not mtxt.startswith("/"):
            _set_ui_state("")
            rsid = awaiting.split(":", 1)[1]
            rename_session(rsid, mtxt)
            tg_call("sendMessage", {"chat_id": cid, "text": f"✅ عنوان نشست <code>/s_{rsid}</code> به <b>{mtxt}</b> تغییر یافت.", "parse_mode": "HTML"}); return
        if awaiting == "jump" and mtxt.isdigit():
            _set_ui_state("")
            t, kb = render_logs(int(mtxt))
            tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb}); return
        if awaiting == "del" and re.match(r"^\d+(?:\s*[-–—]\s*\d+)?$", mtxt):
            _set_ui_state("")
            nums = [int(x) for x in re.findall(r"\d+", mtxt)]
            note = delete_log_page_range(nums[0], nums[-1])
            t, kb = render_logs(1, notice=note)
            tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb}); return
        if awaiting == "dbg_scope" and mtxt.startswith("/"):
            _set_ui_state(""); set_project_scope(mtxt)
            tg_call("sendMessage", {"chat_id": cid, "text": sys_overview(), "parse_mode": "HTML", "reply_markup": debug_kb()}); return
        if awaiting == "dbg_protect" and mtxt.startswith("/"):
            _set_ui_state(""); add_protected_path(mtxt)
            tg_call("sendMessage", {"chat_id": cid, "text": sys_overview(), "parse_mode": "HTML", "reply_markup": debug_kb()}); return
        if mtxt.startswith("/bug") or mtxt.startswith("/dg"):
            from .issue_mgr import create_issue
            from .vault_manager import get_bot_token_by_name
            kind = "bug" if mtxt.startswith("/bug") else "suggestion"
            body_txt = mtxt.split(None, 1)[1].strip() if len(mtxt.split(None, 1)) > 1 else ""
            if not body_txt:
                tg_call("sendMessage", {"chat_id": cid, "text": f"⚠️ فرمت: <code>/{'bug' if kind=='bug' else 'dg'} &lt;متن&gt;</code>", "parse_mode": "HTML"})
                return
            uac_tok = get_bot_token_by_name("uac-bot")
            res_i = create_issue(kind, body_txt, bot_token=uac_tok, msg=msg)
            if res_i.get("ok"):
                it = res_i["issue"]
                tg_call("sendMessage", {"chat_id": cid, "text": f"✅ ثبت شد: <code>{it['id']}</code> ({'باگ' if kind=='bug' else 'پیشنهاد'} | تصاویر: {len(it['images'])})", "parse_mode": "HTML"})
            else:
                tg_call("sendMessage", {"chat_id": cid, "text": f"⚠️ خطا: {res_i.get('error')}"})
            return

        if awaiting.startswith("pub_ren:") and mtxt and not mtxt.startswith("/"):
            pkey = awaiting.split(":", 1)[1].strip()
            _set_ui_state("")
            note = set_pub_meta_label(pkey, mtxt)
            t, kb = render_vault_home_mcp("pub")
            tg_call("sendMessage", {"chat_id": cid, "text": f"{note}\n\n{t}", "parse_mode": "HTML", "reply_markup": kb}); return
        if awaiting.startswith("pub_rot:") and mtxt and not mtxt.startswith("/"):
            pkey = awaiting.split(":", 1)[1].strip()
            _set_ui_state("")
            if msg.get("message_id"):
                tg_call("deleteMessage", {"chat_id": cid, "message_id": msg["message_id"]})
            note = set_pub_secret(pkey, mtxt)
            t, kb = render_vault_home_mcp("pub")
            tg_call("sendMessage", {"chat_id": cid, "text": note + "\n\n" + t, "parse_mode": "HTML", "reply_markup": kb})
            return
        if awaiting.startswith("bot_rot:") and mtxt and not mtxt.startswith("/"):
            bname = awaiting.split(":", 1)[1].strip()
            _set_ui_state("")
            if msg.get("message_id"):
                tg_call("deleteMessage", {"chat_id": cid, "message_id": msg["message_id"]})
            note = update_bot_token(bname, mtxt)
            t, kb = render_bot_detail(bname, notice=note)
            tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
            return
        if awaiting.startswith("swp_rot:") and mtxt and not mtxt.startswith("/"):
            alias = awaiting.split(":", 1)[1].strip()
            _set_ui_state("")
            if msg.get("message_id"):
                tg_call("deleteMessage", {"chat_id": cid, "message_id": msg["message_id"]})
            note = rotate_swp_account_token(alias, mtxt)
            t, kb = render_vault_home_mcp()
            tg_call("sendMessage", {"chat_id": cid, "text": note + "\n\n" + t, "parse_mode": "HTML", "reply_markup": kb})
            return
        if awaiting == "swp_query" and mtxt and not mtxt.startswith("/"):
            _set_ui_state("")
            t, kb = render_swp_query_results(mtxt)
            tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
            return
        if awaiting == "ask_r9" and mtxt.startswith("sk-"):
            _set_ui_state("")
            note = rotate_r9_key(mtxt)
            t, kb = render_vault_home_mcp()
            tg_call("sendMessage", {"chat_id": cid, "text": note + "\n\n" + t, "parse_mode": "HTML", "reply_markup": kb})
            return
        _set_ui_state("")

        find_cmd = "/" + _get_swp_kv("swp_find_cmd", "find").lstrip("/")
        if mtxt == find_cmd or mtxt.startswith(find_cmd + " "):
            fq = mtxt[len(find_cmd):].strip()
            t, kb = render_swp_query_results(fq)
            tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb}); return
        if mtxt in ("/close", "/end", "پایان نشست"):
            ses = get_or_create_session("uac", mtxt)
            rep_t, rep_kb = close_session_and_report(ses["session_id"])
            tg_call("sendMessage", {"chat_id": cid, "text": rep_t, "parse_mode": "HTML", "reply_markup": rep_kb}); return
        if mtxt in ("/start", "/panel", "پنل", "پنل مدیر", "خانه"):
            t, kb = render_home(); tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb}); return
        if mtxt.startswith("/n_"):
            nid = mtxt[3:].split()[0].strip()
            t, kb = render_notif_detail_v2(nid)
            tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb}); return
        if mtxt.startswith("/l_"):
            lid_s = mtxt[3:].split()[0].strip()
            if lid_s.isdigit():
                t, kb = render_log_detail(int(lid_s))
                tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb}); return
        if mtxt.startswith("/notif"):
            t, kb = render_notifications("all", 1); tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb}); return
        if mtxt.startswith("/logs"):
            pg = int(mtxt.split()[1]) if len(mtxt.split()) > 1 and mtxt.split()[1].isdigit() else 1
            t, kb = render_logs(pg); tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb}); return
        if mtxt.startswith("/log") and not mtxt.startswith("/logs"):
            parts = mtxt.split()
            lid = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
            t, kb = render_log_detail(lid); tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb}); return
        if mtxt in ("/dbugr", "/dbugrroot"):
            set_dbg_mode("root" if mtxt == "/dbugrroot" else "dbugr")
            tg_call("sendMessage", {"chat_id": cid, "text": sys_overview(), "parse_mode": "HTML", "reply_markup": debug_kb()}); return
        if mtxt.startswith("/scope "):
            set_project_scope(mtxt.split(" ", 1)[1])
            tg_call("sendMessage", {"chat_id": cid, "text": sys_overview(), "parse_mode": "HTML", "reply_markup": debug_kb()}); return
        if mtxt.startswith("/protect "):
            add_protected_path(mtxt.split(" ", 1)[1])
            tg_call("sendMessage", {"chat_id": cid, "text": sys_overview(), "parse_mode": "HTML", "reply_markup": debug_kb()}); return
        if mtxt == "/selftest":
            tg_call("sendMessage", {"chat_id": cid, "text": run_selftest(), "parse_mode": "HTML"}); return
        if mtxt in ("/debug", "/status"):
            tg_call("sendMessage", {"chat_id": cid, "text": sys_overview(), "parse_mode": "HTML", "reply_markup": debug_kb()}); return
        if mtxt.startswith("/inspect ") or mtxt.startswith("/cat "):
            arg = mtxt.split(" ", 1)[1]
            tg_call("sendMessage", {"chat_id": cid, "text": inspect_target(arg), "parse_mode": "HTML"}); return
        if mtxt.startswith("/fix "):
            raw = mtxt[5:].strip()
            path_part, note = (raw.split("|", 1) + [""])[:2]
            snap = inspect_target(path_part.strip())
            log_dbg_event("fix_req", path_part.strip(), note.strip())
            _sent_gw = False
            try:
                import importlib.util as _iu, urllib.request as _ur
                _sp = _iu.spec_from_file_location("swp_vm", "/srv/bzrg/teams/atsh/swp/vault/vault_manager.py")
                _vm = _iu.module_from_spec(_sp); _sp.loader.exec_module(_vm)
                _tok = _vm.get_secret("pub_a2a_gateway_token") or ""
                if _tok:
                    _fx = _ur.Request("http://127.0.77.1:7060/sync_send", data=json.dumps({"msg_id": f"fix_{int(time.time()*1000)}", "conv": f"uac-bot:{cid}", "bot": "uac-bot", "agent": "muss/dbugr", "via": "uac_fix", "kind": "request", "required_capability": "audit.quick", "text": f"درخواست دیباگ برای مسیر {path_part.strip()}: {note.strip()}"}, ensure_ascii=False).encode("utf-8"), headers={"Content-Type": "application/json", "Authorization": f"Bearer {_tok}"}, method="POST")
                    _ur.urlopen(_fx, timeout=5).read()
                    _sent_gw = True
            except Exception:
                _sent_gw = False
            if not _sent_gw:
                enqueue_to_muse("uac_debugger", cid, f"درخواست دیباگ برای مسیر {path_part.strip()}:\n{note.strip()}\n\n{snap}")
            tg_call("sendMessage", {"chat_id": cid, "text": "🛠️ گزارش مسیر گرفته شد و برای ایجنت فعال MCP ارسال شد.", "parse_mode": "HTML"}); return
        if mtxt == "/routes":
            t, kb = render_channels(); tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb}); return
        if any(k in mtxt for k in ("پنل", "ماتریس", "مجوزها", "مدیریت")):
            t, kb = render_home(); tg_call("sendMessage", {"chat_id": cid, "text": t, "parse_mode": "HTML", "reply_markup": kb})
        else:
            tg_call("sendChatAction", {"chat_id": cid, "action": "typing"})
            rep = msg.get("reply_to_message") or {}
            rep_txt = (rep.get("text") or rep.get("caption") or "").strip()
            ses = get_or_create_session("uac", mtxt)
            append_message(ses["session_id"], "User", mtxt, tg_msg_id=msg.get("message_id"))
            ans = run_conscious_agent("UAC-Guardian-Advisor", cid, mtxt, reply_context=rep_txt)
            sr = tg_call("sendMessage", {"chat_id": cid, "text": f"{ans}\n\n🗂 <i>نشست /s_{ses['session_id']}</i>", "parse_mode": "HTML"})
            sent_mid = ((sr or {}).get("result") or {}).get("message_id")
            append_message(ses["session_id"], "UAC", ans, tg_msg_id=sent_mid)
