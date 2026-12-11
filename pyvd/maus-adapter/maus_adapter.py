import re
#!/usr/bin/env python3
import json, os, re, sqlite3, sys, time, urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, "/srv/bzrg/agents")
sys.path.insert(0, "/srv/bzrg/pyvd")
from loader import AGENTS_ROOT, run_agent_tool

BASE_DIR = Path("/srv/bzrg/pyvd/maus-adapter")
USERS_FILE = BASE_DIR / "users.json"
USER_DB_DIR = BASE_DIR / "data" / "users"
USER_STORAGE_ROOT = Path("/srv/bzrg/storage/users")
INST_DIR = Path("/srv/bzrg/teams/baad")

UAC_GATE_URL = "http://127.0.77.1:7010/uac/gate"
UAC_REQ_URL = "http://127.0.77.1:7010/uac/request"

def load_env() -> dict:
    env = {}
    ep = BASE_DIR / ".env"
    if ep.exists():
        for line in ep.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env

ENV = load_env()
HOST = ENV.get("MAUS_ADAPTER_HOST", "127.0.77.1")
PORT = int(ENV.get("MAUS_ADAPTER_PORT", "7030"))
API_TOKEN = ENV.get("MAUS_ADAPTER_TOKEN", "")

def get_user_profile(user_id: str) -> dict | None:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", user_id or "admin") or "admin"
    data = json.loads(USERS_FILE.read_text(encoding="utf-8"))
    prof = data.get("users", {}).get(safe_id)
    if not prof or not prof.get("enabled", False):
        return None
    prof["user_id"] = safe_id
    return prof

def get_user_db(user_id: str) -> sqlite3.Connection:
    USER_DB_DIR.mkdir(parents=True, exist_ok=True)
    db_path = USER_DB_DIR / f"{user_id}.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            core TEXT DEFAULT 'forge'
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            action TEXT NOT NULL,
            decision TEXT NOT NULL,
            detail TEXT DEFAULT ''
        )
    """)
    conn.commit()
    return conn

def check_uac_gate(user_id: str, role: str, target: str) -> tuple[str, str]:
    perm = "write" if role == "owner" else "read"
    payload = {
        "agent": f"maus:{user_id}",
        "actor": f"maus:{user_id}",
        "channel": "maus_adapter",
        "perm": perm,
        "target": target,
    }
    try:
        req = urllib.request.Request(
            UAC_GATE_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        res = json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))
        if res.get("allowed") is True:
            decision = "ALLOW"
        elif res.get("pending") is True:
            decision = "ASK"
        elif str(res.get("decision", "")).upper() in ("ALLOW", "ASK", "DENY"):
            decision = str(res["decision"]).upper()
        else:
            decision = "DENY"
        reason = str(res.get("reason") or "")
        if decision == "ASK":
            req2 = urllib.request.Request(
                UAC_REQ_URL,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req2, timeout=5).read()
        return decision, reason
    except Exception as e:
        return "DENY", f"UAC unreachable: {e}"

def select_core(text: str, default_core: str) -> str:
    q = text.lower()
    if any(k in q for k in ("پادکست", "تصویر", "عکس", "فایل", "سند", "podcast", "image")):
        return "prism"
    if any(k in q for k in ("جستجو", "خزنده", "لینک", "تحقیق", "crawl", "search")):
        return "intel"
    if any(k in q for k in ("دیسک", "درایو", "بکاپ", "تخلیه", "swp", "storage")):
        return "ops"
    return default_core if default_core in ("forge", "prism", "intel", "ops") else "forge"


CORE_TOOLS = {
    "intel": [
        {"dept": "intel", "agent": "crawler", "tool": "web_extract", "desc": "Crawl/extract text from a URL: params={url}"},
        {"dept": "intel", "agent": "crawler", "tool": "gh_search", "desc": "Search GitHub repos: params={query}"},
        {"dept": "intel", "agent": "paperbot", "tool": "doi_lookup", "desc": "Lookup paper metadata by DOI: params={doi}"},
    ],
    "forge": [
        {"dept": "muss", "agent": "codr", "tool": "code_search", "desc": "Search Python code in /srv/bzrg: params={query}"},
        {"dept": "muss", "agent": "dbugr", "tool": "quick_audit", "desc": "Quick system health audit: params={}"},
    ],
    "prism": [
        {"dept": "muss", "agent": "file_ops", "tool": "file_info", "desc": "Inspect file metadata in storage: params={path}"},
    ],
    "ops": [
        {"dept": "ops", "agent": "swp", "tool": "list_ledger", "desc": "List SWP ledger items: params={}"},
    ],
}

def _log_maus_event(level: str, event: str, detail: dict):
    from datetime import datetime, timezone
    rec = {"ts": datetime.now(timezone.utc).isoformat(), "level": level, "component": "maus_adapter", "event": event, "detail": detail}
    try:
        with open("/srv/bzrg/pyvd/maus-adapter/maus_events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass

def _run_governed_tool(uid: str, role: str, dept: str, agent: str, tool: str, params: dict) -> dict:
    # Gate 2: mandatory UAC check (Fail-Closed)
    dec, reason = check_uac_gate(uid, role, f"tool:{tool}")
    _log_maus_event("INFO", "tool_uac_check", {"uid": uid, "tool": tool, "decision": dec, "reason": reason})
    if dec != "ALLOW":
        return {"ok": False, "blocked_by_uac": True, "decision": dec, "reason": reason}
    # Gate 2: path traversal guard on params
    for k, v in (params or {}).items():
        if isinstance(v, str) and ".." in v:
            return {"ok": False, "error": "path_traversal_blocked"}
    import sys as _sys
    if "/srv/bzrg/agents" not in _sys.path:
        _sys.path.insert(0, "/srv/bzrg/agents")
    from loader import run_agent_tool
    try:
        res = run_agent_tool(dept, agent, tool, params or {})
        return res
    except Exception as e:
        _log_maus_event("ERROR", "tool_exec_error", {"uid": uid, "tool": tool, "error": str(e)})
        return {"ok": False, "error": str(e)}


def _detect_core_from_req(body: dict, user_text: str, default_core: str) -> str:
    m = str(body.get("model", "")).lower()
    for c in ("intel", "forge", "prism", "ops"):
        if c in m:
            return c
    msgs = body.get("messages") or []
    sys_msg = ""
    for msg in msgs:
        if msg.get("role") == "system":
            sys_msg += " " + str(msg.get("content", ""))
    sl = sys_msg.lower()
    for c in ("intel", "forge", "prism", "ops"):
        if f"name: {c}" in sl or f"you are {c}" in sl or f" {c} " in sl[:180]:
            return c
    return select_core(user_text, default_core)

def _detect_explicit_tool(user_text: str):
    t = user_text.strip()
    tl = t.lower()
    m_u = re.search(r"https?://[^\s\}\]\)\"'<>]+", t)
    if "web_extract" in tl and m_u:
        return ("intel", "crawler", "web_extract", {"url": m_u.group(0)})
    if "gh_search" in tl:
        q = re.sub(r"gh_search", "", t, flags=re.I).strip()
        return ("intel", "crawler", "gh_search", {"query": q[:100]})
    if "doi_lookup" in tl:
        m_d = re.search(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", t)
        if m_d:
            return ("intel", "paperbot", "doi_lookup", {"doi": m_d.group(0)})
    if "code_search" in tl:
        words = [w.strip(".,:;'`") for w in t.split() if re.match(r"^[A-Za-z_][A-Za-z0-9_]{2,}$", w.strip(".,:;'`")) and w.lower() != "code_search"]
        q = words[0] if words else t
        return ("muss", "codr", "code_search", {"query": q})
    if "quick_audit" in tl:
        return ("muss", "dbugr", "quick_audit", {})
    if "list_ledger" in tl:
        return ("ops", "swp", "list_ledger", {})
    return None

def execute_with_core(user_prof: dict, user_text: str, req_body: dict = None) -> tuple[str, str]:
    uid = user_prof["user_id"]
    user_dir = USER_STORAGE_ROOT / uid
    user_dir.mkdir(parents=True, exist_ok=True)

    core = _detect_core_from_req(req_body or {}, user_text, user_prof.get("default_core", "forge"))
    cfg = json.loads((INST_DIR / core / "config.json").read_text(encoding="utf-8"))
    id_file = INST_DIR / core / "workspace" / "IDENTITY.md"
    identity = id_file.read_text(encoding="utf-8") if id_file.exists() else core

    conn = get_user_db(uid)
    limit = int(user_prof.get("max_history", 15))
    hist_rows = conn.execute("SELECT role, content FROM messages ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    history = [{"role": r["role"], "content": r["content"]} for r in reversed(hist_rows)]

    # استعلام از UAC برای انتخاب پویا بین 9router، mcpv1 و mcpv2
    uac_req = urllib.request.Request(
        "http://127.0.77.1:7010/uac/decide",
        data=json.dumps({"agent": f"maus:{uid}", "preferred": user_prof.get("preferred_route", "")}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    route_dec = json.loads(urllib.request.urlopen(uac_req, timeout=5).read().decode("utf-8"))
    if not route_dec.get("allowed"):
        raise RuntimeError(route_dec.get("message", "UAC blocked all routes"))

    selected_route = route_dec["selected"]
    avail = CORE_TOOLS.get(core, [])
    tools_desc = "\n".join(f"- {t['dept']}/{t['agent']}/{t['tool']}: {t['desc']}" for t in avail)
    sys_prompt = (
        f"{identity}\n"
        f"کاربر فعلی: {uid} | مسیر فعال تاییدشده توسط UAC: {selected_route}\n"
        f"ابزارهای واقعی در دسترس تو:\n{tools_desc}\n"
        "اگر کاربر صراحتاً خواست یک URL کرال شود، کدی جستجو شود یا DOI/سرویسی بررسی شود، فقط یک JSON خالص به شکل زیر برگردان تا اجرا شود:\n"
        '{"tool_call": {"dept": "...", "agent": "...", "tool": "...", "params": {...}}}\n'
        "در غیر این صورت پاسخ را کاملاً طبیعی، روان و کامل به همان زبان پیام کاربر بنویس."
    )

    if selected_route.startswith("mcpv"):
        import importlib.util as _iu
        _sp = _iu.spec_from_file_location("swp_vm", "/srv/bzrg/teams/atsh/swp/vault/vault_manager.py")
        _vm = _iu.module_from_spec(_sp); _sp.loader.exec_module(_vm)
        _itok = _vm.get_secret("pub_registry_token") or ""
        sec_req = urllib.request.Request(
            "http://127.0.77.1:7050/webhook",
            data=json.dumps({"bot": "codr-bot", "agent": f"maus/{core}", "text": user_text, "conv": f"maus:{uid}", "sync": True}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Internal-Token": _itok},
            method="POST",
        )
        sec_res = json.loads(urllib.request.urlopen(sec_req, timeout=25).read().decode("utf-8"))
        return f"{core}:{selected_route}", str(sec_res.get("reply") or "درخواست شما در صف بررسی ثبت شد.")

    prov = cfg["models"]["providers"]["9R"]
    raw_m = cfg["agents"]["defaults"]["model"]["primary"]
    model = raw_m.split("/", 1)[1] if "/" in raw_m else raw_m
    messages = [{"role": "system", "content": sys_prompt}] + history + [{"role": "user", "content": user_text}]

    exp_tool = _detect_explicit_tool(user_text)
    if exp_tool:
        d_dept, d_ag, d_tool, d_params = exp_tool
        t_res = _run_governed_tool(uid, user_prof.get("role", "guest"), d_dept, d_ag, d_tool, d_params)
        t_snip = json.dumps(t_res, ensure_ascii=False)[:3500]
        messages.append({"role": "user", "content": f"نتیجه واقعی اجرای ابزار {d_tool} (از طریق UAC):\n{t_snip}\nبر اساس همین نتیجه واقعی، پاسخ دقیق و خلاصه را به کاربر بده."})

    req = urllib.request.Request(
        f"{prov['base_url']}/chat/completions",
        data=json.dumps({"model": model, "temperature": 0.6, "messages": messages, "stream": False}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {prov['api_key']}"},
        method="POST",
    )
    res = _post_llm(req)
    reply = res["choices"][0]["message"]["content"].strip()

    # Check if LLM requested a governed tool call
    m_tc = re.search(r'\{\s*"tool_call"\s*:.*\}', reply, re.S)
    if m_tc:
        try:
            tc_obj = json.loads(m_tc.group(0))["tool_call"]
            t_res = _run_governed_tool(
                uid, user_prof.get("role", "guest"),
                str(tc_obj.get("dept", "")), str(tc_obj.get("agent", "")),
                str(tc_obj.get("tool", "")), tc_obj.get("params") or {}
            )
            t_snippet = json.dumps(t_res, ensure_ascii=False)[:3000]
            messages.append({"role": "assistant", "content": reply})
            messages.append({"role": "user", "content": f"نتیجه واقعی ابزار:\n{t_snippet}\nحالا بر اساس این نتیجه، پاسخ نهایی و شفاف به کاربر بده."})
            req2 = urllib.request.Request(
                f"{prov['base_url']}/chat/completions",
                data=json.dumps({"model": model, "temperature": 0.4, "messages": messages, "stream": False}, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {prov['api_key']}"},
                method="POST",
            )
            res2 = _post_llm(req2)
            reply = res2["choices"][0]["message"]["content"].strip()
        except Exception as e:
            _log_maus_event("ERROR", "tool_loop_failed", {"uid": uid, "error": str(e)})

    return f"{core}:{selected_route}", reply


def _post_llm(req):
    for attempt in range(3):
        try:
            raw_body = urllib.request.urlopen(req, timeout=60).read().decode("utf-8").strip()
            if raw_body.startswith("{"):
                return json.loads(raw_body)
            chunks = []
            last_obj = {}
            for line in raw_body.splitlines():
                line = line.strip()
                if not line or line == "data: [DONE]":
                    continue
                if line.startswith("data: "):
                    line = line[6:].strip()
                try:
                    obj = json.loads(line)
                    last_obj = obj
                    ch0 = (obj.get("choices") or [{}])[0]
                    part = (ch0.get("delta") or {}).get("content") or (ch0.get("message") or {}).get("content") or ""
                    if part:
                        chunks.append(part)
                except Exception:
                    pass
            if chunks:
                return {"choices": [{"message": {"content": "".join(chunks)}}]}
            if not last_obj or "choices" not in last_obj:
                raise RuntimeError("Empty LLM response")
            return last_obj
        except Exception:
            if attempt == 2:
                raise
            time.sleep(1.5)

class AdapterHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code: int, obj: dict):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _auth_ok(self) -> bool:
        if not API_TOKEN:
            return False
        auth = self.headers.get("Authorization", "")
        x_tok = self.headers.get("X-Adapter-Token", "")
        return auth == f"Bearer {API_TOKEN}" or x_tok == API_TOKEN

    def do_GET(self):
        path = urlparse(self.path).path.rstrip("/")
        if path in ("", "/health"):
            self._send(200, {"ok": True, "service": "bzrg-maus-adapter", "uac_gate": UAC_GATE_URL})
            return
        if not self._auth_ok():
            self._send(401, {"error": {"message": "Unauthorized"}})
            return
        if path == "/v1/models":
            self._send(200, {
                "object": "list",
                "data": [
                    {"id": "ccil-governed", "object": "model", "owned_by": "bzrg-uac"},
                    {"id": "ccil-forge", "object": "model", "owned_by": "bzrg-uac"},
                    {"id": "ccil-prism", "object": "model", "owned_by": "bzrg-uac"},
                ],
            })
            return
        self._send(404, {"error": {"message": "Not found"}})

    def do_POST(self):
        if not self._auth_ok():
            self._send(401, {"error": {"message": "Unauthorized"}})
            return
        ln = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln else {}
        path = urlparse(self.path).path.rstrip("/")

        if path not in ("/v1/chat/completions", "/maus/chat"):
            self._send(404, {"error": {"message": "Not found"}})
            return

        user_id = self.headers.get("X-User-Id") or body.get("user") or "admin"
        prof = get_user_profile(user_id)
        if not prof:
            self._send(403, {"error": {"message": f"User '{user_id}' is not enabled in CCIL."}})
            return

        msgs = body.get("messages") or []
        user_text = ""
        if msgs:
            last = msgs[-1].get("content", "")
            user_text = last if isinstance(last, str) else json.dumps(last, ensure_ascii=False)
        else:
            user_text = str(body.get("text") or "").strip()

        if not user_text:
            self._send(400, {"error": {"message": "Empty prompt"}})
            return

        uid = prof["user_id"]
        now = datetime.now(timezone.utc).isoformat()
        decision, reason = check_uac_gate(uid, prof.get("role", "member"), f"maus_chat:{uid}")

        conn = get_user_db(uid)
        conn.execute("INSERT INTO audit_log (ts, action, decision, detail) VALUES (?, 'chat', ?, ?)", (now, decision, reason))
        conn.commit()

        if decision == "DENY":
            conn.close()
            self._send(403, {"error": {"message": f"Blocked by UAC Gate: {reason}"}})
            return
        if decision == "ASK":
            conn.close()
            reply_txt = "⏳ درخواست شما برای تایید امنیتی به کارت UAC ادمین ارسال شد."
            core = "uac"
        else:
            try:
                core, reply_txt = execute_with_core(prof, user_text, body)
                conn.execute("INSERT INTO messages (ts, role, content, core) VALUES (?, 'user', ?, ?)", (now, user_text, core))
                conn.execute("INSERT INTO messages (ts, role, content, core) VALUES (?, 'assistant', ?, ?)", (datetime.now(timezone.utc).isoformat(), reply_txt, core))
                conn.commit()
            except Exception as e:
                conn.close()
                self._send(502, {"error": {"message": f"Core execution error: {e}"}})
                return
        conn.close()

        if path == "/maus/chat":
            self._send(200, {"ok": True, "user_id": uid, "core": core, "reply": reply_txt})
            return

        cid = f"chatcmpl-{int(time.time())}"
        created = int(time.time())
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            chunk1 = {
                "id": cid, "object": "chat.completion.chunk", "created": created,
                "model": f"ccil-{core}",
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply_txt}, "finish_reason": None}]
            }
            chunk2 = {
                "id": cid, "object": "chat.completion.chunk", "created": created,
                "model": f"ccil-{core}",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]
            }
            self.wfile.write(f"data: {json.dumps(chunk1, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.write(f"data: {json.dumps(chunk2, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        self._send(200, {
            "id": cid,
            "object": "chat.completion",
            "created": created,
            "model": f"ccil-{core}",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": reply_txt},
                "finish_reason": "stop",
            }],
        })

if __name__ == "__main__":
    ThreadingHTTPServer((HOST, PORT), AdapterHandler).serve_forever()
