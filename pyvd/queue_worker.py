#!/usr/bin/env python3
import html, json, os, re, sys, time, urllib.request
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/agents")
sys.path.insert(0, "/srv/bzrg/pyvd")

from cycle_tracker import get_current_cycle_info, record_response_latency
from loader import AGENTS_ROOT, run_agent_tool
from session_hub import get_or_create_session, append_message, build_cross_bot_handoff_card

INBOX_FILE = Path("/srv/bzrg/muss/agents/codr0/queue/inbox.jsonl")
OFFSET_FILE = Path("/srv/bzrg/muss/agents/codr0/queue/worker_offset.json")
INST_DIR = Path("/srv/bzrg/teams/baad")
BOTS_DIR = Path("/srv/bzrg/bots")

ROUTE_MAP = {
    "codr-bot": ("forge", "codr-bot"),
    "blendr-bot": ("prism", "blendr-bot"),
    "Blendr": ("prism", "blendr-bot"),
    "crawlr-bot": ("intel", "crawlr-bot"),
    "feynr-bot": ("feynman", "feynr-bot"),
    "uac-bot": ("ops", "uac-bot"),
    "muss-bot": ("forge", "codr-bot"),
    "nuls-bot": ("ops", "uac-bot"),
}

def load_offset() -> int:
    if OFFSET_FILE.exists():
        try:
            return int(json.loads(OFFSET_FILE.read_text(encoding="utf-8")).get("offset", 0))
        except Exception:
            pass
    return INBOX_FILE.stat().st_size if INBOX_FILE.exists() else 0

def save_offset(pos: int):
    OFFSET_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = OFFSET_FILE.with_name(f".{OFFSET_FILE.name}.tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(json.dumps({"offset": pos})); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, OFFSET_FILE)

def get_bot_token(bot_name: str) -> str:
    env_p = BOTS_DIR / bot_name / ".env"
    if env_p.exists():
        for line in env_p.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("BOT_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    svc_p = Path(f"/etc/systemd/system/ccil-{bot_name}.service")
    if svc_p.exists():
        for line in svc_p.read_text(encoding="utf-8").splitlines():
            if "BOT_TOKEN=" in line:
                return line.split("BOT_TOKEN=", 1)[1].strip().strip('"').strip("'")
    return ""

def tg_send(bot_name: str, chat_id: int, text: str, parse_mode: str = "HTML") -> bool:
    token = get_bot_token(bot_name)
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    ok_all = True
    for chunk in [text[i:i+3900] for i in range(0, len(text), 3900)] or ["(خروجی خالی)"]:
        body = {"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True}
        if parse_mode:
            body["parse_mode"] = parse_mode
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
        try:
            res = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
            if not res.get("ok"):
                ok_all = False
        except Exception as e:
            ok_all = False
            print(f"[TG ERR {bot_name}] {e}", flush=True)
    return ok_all

def get_agent_brain(src: str) -> str:
    try:
        ag = src.split(":", 1)[1].split("/")[-1].strip() if ":" in src else ""
        if not ag:
            return "9router"
        with urllib.request.urlopen(f"http://127.0.77.1:7010/uac/brain?agent={ag}", timeout=2) as r:
            return json.loads(r.read().decode("utf-8")).get("brain", "9router")
    except Exception:
        return "9router"

def uac_audit(actor: str, target: str) -> bool:
    try:
        payload = json.dumps({"agent": actor, "channel": "queue_worker", "route": target}).encode("utf-8")
        req = urllib.request.Request("http://127.0.77.1:7010/uac/gate", data=payload, headers={"Content-Type": "application/json"}, method="POST")
        res = json.loads(urllib.request.urlopen(req, timeout=4).read().decode("utf-8"))
        return bool(res.get("allowed", False))
    except Exception as e:
        print(json.dumps({"event": "uac_audit_error", "actor": actor, "target": target, "error": str(e)}), flush=True)
        return False

def list_available_tools() -> str:
    items = []
    if AGENTS_ROOT.exists():
        for ui_file in AGENTS_ROOT.glob("*/*/UI.json"):
            ag = f"{ui_file.parent.parent.name}/{ui_file.parent.name}"
            try:
                data = json.loads(ui_file.read_text(encoding="utf-8"))
                for cmd, spec in data.get("commands", {}).items():
                    items.append(f"- {ag} :: {cmd} ({spec.get('desc', '')})")
            except Exception:
                pass
    return "\n".join(items[:45])

def load_instance_context(inst_name: str) -> str:
    ws = INST_DIR / inst_name / "workspace"
    parts = []
    for fname in ("IDENTITY.md", "SOUL.md", "SHARED_BRAIN.md"):
        fp = ws / fname
        if fp.exists():
            content = fp.read_text(encoding="utf-8").strip()
            if content:
                parts.append(f"--- {fname} ---\n{content}")
    return "\n\n".join(parts) if parts else inst_name

def _post_llm(req):
    for attempt in range(3):
        try:
            raw_body = urllib.request.urlopen(req, timeout=60).read().decode("utf-8").strip()
            if raw_body.startswith("{"):
                return json.loads(raw_body)
            chunks = []
            last_obj = {}
            for l in raw_body.splitlines():
                l = l.strip()
                if not l or l == "data: [DONE]":
                    continue
                if l.startswith("data: "):
                    l = l[6:].strip()
                try:
                    obj = json.loads(l)
                    last_obj = obj
                    ch0 = (obj.get("choices") or [{}])[0]
                    part = (ch0.get("delta") or {}).get("content") or (ch0.get("message") or {}).get("content") or ""
                    if part:
                        chunks.append(part)
                except Exception:
                    pass
            last_obj["_assembled_text"] = "".join(chunks)
            return last_obj
        except Exception:
            if attempt == 2:
                raise
            time.sleep(1.5)

def call_instance(inst_name: str, source_tag: str, user_text: str) -> str:
    cfg_path = INST_DIR / inst_name / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    inst_ctx = load_instance_context(inst_name)

    prov = cfg["models"]["providers"]["9R"]
    raw_m = cfg["agents"]["defaults"]["model"]["primary"]
    model = raw_m.split("/", 1)[1] if "/" in raw_m else raw_m
    tools_desc = list_available_tools()

    sys_prompt = (
        f"{inst_ctx}\n\n"
        f"مسیر درخواست فعلی: {source_tag}\n"
        "تو یک هسته اجرایی CCIL روی سرور mere-cat هستی. پاسخ را کوتاه، دقیق، عملیاتی و به زبان فارسی بده.\n"
        "اگر کاربر درخواست اجرای ابزار مشخصی از لیست زیر را دارد، در خط اول پاسخ دقیقاً بنویس:\n"
        "CALL_TOOL: <dept/agent> | <cmd_name> | <arg>\n"
        "در غیر این صورت مستقیماً تحلیل یا پاسخ اجرایی را بنویس.\n\n"
        f"ابزارهای ثبت‌شده:\n{tools_desc}"
    )

    body = {
        "model": model,
        "stream": False,
        "temperature": 0.4,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_text},
        ],
    }
    req = urllib.request.Request(
        f"{prov['base_url']}/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {prov['api_key']}"},
        method="POST",
    )
    res = _post_llm(req)
    if "error" in res:
        raise RuntimeError(str(res["error"]))
    choice = (res.get("choices") or [{}])[0]
    msg_obj = choice.get("message") or choice.get("delta") or {}
    reply = (msg_obj.get("content") or res.get("_assembled_text") or "").strip()
    if not reply:
        raise RuntimeError(f"پاسخ خالی از مدل: {str(res)[:160]}")

    if reply.startswith("CALL_TOOL:"):
        parts = [p.strip() for p in reply.split("\n", 1)[0].replace("CALL_TOOL:", "").split("|")]
        if len(parts) >= 2:
            ag, cmd = parts[0], parts[1]
            arg = parts[2] if len(parts) > 2 else ""
            ui_file = AGENTS_ROOT / ag / "UI.json"
            if ui_file.exists():
                ui = json.loads(ui_file.read_text(encoding="utf-8"))
                if cmd in ui.get("commands", {}):
                    cmd_spec = ui["commands"][cmd]
                    raw_tool = cmd_spec.get("tool", cmd) if isinstance(cmd_spec, dict) else str(cmd_spec)
                    tool_name = raw_tool.removeprefix("cmd_")
                    dept_n, ag_n = ag.split("/", 1) if "/" in ag else ("muss", ag)
                    t_params = {"query": arg, "goal": arg} if arg and not str(arg).startswith("/") else ({"path": arg} if str(arg).startswith("/") else {})
                    tool_out = run_agent_tool(dept_n, ag_n, tool_name, t_params)
                    return f"⚙️ <b>[{html.escape(inst_name)} -> {html.escape(ag)}/{html.escape(cmd)}]</b>\n{html.escape(str(tool_out))}"
    return f"🤖 <b>[{html.escape(inst_name)}]</b>\n{html.escape(reply)}"

def main():
    print("🚀 bzrg-queue-worker v0.2.1 (Full Instance Context + HTML Mode) started.", flush=True)
    pos = load_offset()
    while True:
        try:
            if not INBOX_FILE.exists():
                time.sleep(1)
                continue
            size = INBOX_FILE.stat().st_size
            if size < pos:
                pos = 0
            if size > pos:
                lines_with_pos = []
                with INBOX_FILE.open("rb") as f:
                    f.seek(pos)
                    while True:
                        raw_b = f.readline()
                        if not raw_b:
                            break
                        lines_with_pos.append((raw_b.decode("utf-8", errors="ignore"), f.tell()))
                for raw_line, next_pos in lines_with_pos:
                    prev_pos = pos
                    pos = next_pos
                    raw_line = raw_line.strip()
                    if not raw_line:
                        continue
                    rec = json.loads(raw_line)
                    src = rec.get("source", "")
                    bot_name = src.split(":", 1)[0] if ":" in src else ""
                    if bot_name not in ROUTE_MAP:
                        save_offset(next_pos)
                        continue
                    if get_agent_brain(src) == "mcpv":
                        msg_obj = rec.get("update", {}).get("message", {})
                        chat_id_m = msg_obj.get("chat", {}).get("id")
                        txt_m = re.sub(r"^\[[^\]]+\]\s*(\[[^\]]+\]\s*)?", "", msg_obj.get("text", "")).strip()
                        if not txt_m or not chat_id_m:
                            save_offset(next_pos)
                            continue
                        req_cap_m = ""
                        tl_m = txt_m.lower()
                        if "doi" in tl_m or "arxiv" in tl_m or "مقاله" in tl_m:
                            req_cap_m = "paper.fetch"
                        elif "http://" in tl_m or "https://" in tl_m:
                            req_cap_m = "web.extract"
                        elif "کد" in tl_m or "دیباگ" in tl_m or "def " in tl_m:
                            req_cap_m = "audit.quick"
                        gw_tok = ""
                        try:
                            import importlib.util as _ilu
                            _sp = _ilu.spec_from_file_location("swp_vm_qw", "/srv/bzrg/teams/atsh/swp/vault/vault_manager.py")
                            _vm = _ilu.module_from_spec(_sp)
                            _sp.loader.exec_module(_vm)
                            gw_tok = _vm.get_secret("pub_a2a_gateway_token") or ""
                        except Exception:
                            gw_tok = ""
                        try:
                            _pl = json.dumps({
                                "msg_id": f"qw_{bot_name}_{next_pos}",
                                "conv": f"{bot_name}:{chat_id_m}",
                                "bot": bot_name,
                                "agent": src,
                                "via": "queue_worker",
                                "kind": "request",
                                "text": txt_m,
                                "required_capability": req_cap_m,
                            }, ensure_ascii=False).encode("utf-8")
                            _rq = urllib.request.Request(
                                "http://127.0.77.1:7060/sync_send",
                                data=_pl,
                                headers={"Content-Type": "application/json", "Authorization": f"Bearer {gw_tok}"},
                                method="POST",
                            )
                            with urllib.request.urlopen(_rq, timeout=5) as _resp:
                                _rj = json.loads(_resp.read().decode("utf-8"))
                            if _rj.get("ok"):
                                save_offset(next_pos)
                                continue
                            raise RuntimeError(f"gateway_not_ok: {_rj}")
                        except Exception as _qwe:
                            try:
                                if "/srv/bzrg/teams/atsh/uac" not in sys.path:
                                    sys.path.insert(0, "/srv/bzrg/teams/atsh/uac")
                                from funcs.notif_ledger import log_notification
                                log_notification("queue-worker", f"خطا در بریج به گیت‌وی برای {src}", f"متن: {txt_m[:120]}\nخطا: {_qwe}", urgency="urgent")
                            except Exception:
                                pass
                            pos = prev_pos
                            break
                    inst, dir_name = ROUTE_MAP[bot_name]
                    msg = rec.get("update", {}).get("message", {})
                    chat_id = msg.get("chat", {}).get("id")
                    txt = msg.get("text", "")
                    txt = re.sub(r"^\[[^\]]+\]\s*(\[[^\]]+\]\s*)?", "", txt).strip()
                    if not txt or not chat_id:
                        save_offset(next_pos)
                        continue
                    if uac_audit(inst, src) is False:
                        save_offset(next_pos)
                        continue
                    t0 = time.time()
                    try:
                        ans = call_instance(inst, src, txt)
                    except Exception as e:
                        ans = f"⚠️ خطا در پردازش توسط {inst}: {html.escape(str(e))}"
                    dt = round(time.time() - t0, 1)
                    record_response_latency(dt)
                    cyc = get_current_cycle_info()
                    ses = get_or_create_session(bot_name, txt, teams=[inst])
                    append_message(ses["session_id"], inst, ans, extra_team=inst)
                    ans_with_cycle = f"{ans}\n\n⏱ <i>سیکل #{cyc['cycle']}/56 | ساعت {cyc['now_str']} ({dt}s) | نشست <code>/s_{ses['session_id']}</code></i>"
                    if tg_send(dir_name, chat_id, ans_with_cycle, parse_mode="HTML"):
                        save_offset(next_pos)

                    handoff_flag = Path(f"/srv/bzrg/teams/atsh/work/handoff_{ses['session_id']}.done")
                    teams_now = set(ses.get("teams") or [])
                    if ("muss" in teams_now or bot_name == "codr-bot") and inst in ("forge", "prism", "intel") and not handoff_flag.exists():
                        peer_bot = "crawlr-bot" if dir_name == "codr-bot" else "codr-bot"
                        peer_team = "nuls" if peer_bot == "crawlr-bot" else "muss"
                        card_txt = build_cross_bot_handoff_card(ses["session_id"], peer_team)
                        if card_txt:
                            tg_send(peer_bot, chat_id, card_txt, parse_mode="HTML")
                            handoff_flag.write_text("1", encoding="utf-8")
        except Exception as e:
            print(f"[WORKER LOOP ERR] {e}", flush=True)
        time.sleep(1)

if __name__ == "__main__":
    main()
