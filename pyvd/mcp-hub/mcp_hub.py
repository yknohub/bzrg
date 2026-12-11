import re
import sys
sys.path.insert(0, '/srv/bzrg/teams/atsh/uac')
from funcs.battery_tehran import get_battery_report, save_channel_manifest
#!/usr/bin/env python3
import json, os, re, secrets, sqlite3, time, urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

def _get_expected_token(ch: str) -> str:
    env_map = {}
    ep = Path("/srv/bzrg/pyvd/mcp-hub/.env")
    if ep.exists():
        for l in ep.read_text(encoding="utf-8").splitlines():
            if "=" in l and not l.strip().startswith("#"):
                k, v = l.split("=", 1)
                env_map[k.strip()] = v.strip().strip('"').strip("'")
    num = ch.replace("mcpv", "")
    return env_map.get(f"MCP_V{num}_TOKEN") or env_map.get("MCP_TOKEN") or ""

from urllib.parse import parse_qs, urlparse

HUB_DIR = Path("/srv/bzrg/pyvd/mcp-hub")
ROUTES_FILE = HUB_DIR / "mcp_routes.json"
LOG_FILE = HUB_DIR / "mcp_hub.log"
HUB_TOKEN = os.environ.get("MCP_HUB_TOKEN", "")

NATIVE_TOOLS = [
    {
        "name": "mcpv_bootstrap",
        "description": "Fetch canonical CCIL operational rules, anti-lock queue protocol, and active shift schedule for this mcpv channel.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ment_health_report",
        "description": "Read the latest CCIL infrastructure & NullHub health audit.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "uac_battery_status",
        "description": "Check or report weekly quota percentage (used_pct) and extra credits (extra_used, extra_total) for this mcpv channel to UAC.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "used_pct": {"type": "number", "description": "Weekly quota percentage (0-100)"},
                "extra_used": {"type": "number", "description": "Extra credits used (raw tokens)"},
                "extra_total": {"type": "number", "description": "Extra credits total (raw tokens)"},
                "reset_wd": {"type": "integer", "description": "Weekly reset weekday in Tehran time (0=Mon..6=Sun)"},
                "reset_h": {"type": "integer", "description": "Weekly reset hour in Tehran time (0-23)"},
                "reset_m": {"type": "integer", "description": "Weekly reset minute in Tehran time (0-59)"}
            }
        },
    },
    {
        "name": "registry_lookup",
        "description": "Query fast compiled CCIL registry (council.db) for allowed tools and costs.",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "sync_poll",
        "description": "Read pending A2A packets from ccil-sync gateway. Returns: items[], caps_version, next_poll_hint.",
        "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}, "caps_version": {"type": "string"}}}
    },
    {
        "name": "sync_send",
        "description": "Send a response to a conversation. Server resolves bot/token/chat from conv.",
        "inputSchema": {"type": "object", "properties": {"conv": {"type": "string"}, "kind": {"type": "string", "enum": ["final", "progress"]}, "text": {"type": "string"}, "source": {"type": "string"}, "msg_id": {"type": "string"}, "attachments": {"type": "array"}}, "required": ["conv", "kind", "text"]}
    },
    {
        "name": "sync_ack",
        "description": "Acknowledge processed packets (idempotent).",
        "inputSchema": {"type": "object", "properties": {"msg_ids": {"type": "array", "items": {"type": "string"}}, "status": {"type": "string", "enum": ["acked", "rejected", "poison"]}}, "required": ["msg_ids"]}
    },
    {
        "name": "sync_capabilities",
        "description": "Get full manifest of agents/tools/controls with caps_version.",
        "inputSchema": {"type": "object", "properties": {}}
    },
    {
        "name": "sync_tool",
        "description": "Execute a tool by manifest name (e.g. web.extract, code.search).",
        "inputSchema": {"type": "object", "properties": {"tool": {"type": "string"}, "params": {"type": "object"}}, "required": ["tool"]}
    },
    {
        "name": "sync_battery",
        "description": "Report battery status for a channel.",
        "inputSchema": {"type": "object", "properties": {"channel": {"type": "string"}, "used_pct": {"type": "number"}, "extra_used": {"type": "number"}, "extra_total": {"type": "number"}, "reset_wd": {"type": "integer"}, "reset_h": {"type": "integer"}, "reset_m": {"type": "integer"}}}
    },
    {
        "name": "sync_request",
        "description": "Request UAC approval for sensitive operation.",
        "inputSchema": {"type": "object", "properties": {"target": {"type": "string"}, "risk": {"type": "string"}, "detail": {"type": "string"}}, "required": ["target"]}
    },
]

def log(msg):
    line = f"{datetime.now(timezone.utc).isoformat()} {msg}\n"
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass

def forward_rpc(url, payload):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))

def check_uac_gate(agent: str, target: str) -> dict:
    try:
        return forward_rpc("http://127.0.77.1:7010/uac/gate", {"agent": agent, "target": target})
    except Exception as e:
        return {"allowed": False, "message": f"UAC Gate unreachable: {e}"}

def run_native_tool(name, args):
    if name == "mcpv_bootstrap":
        ch = args.get("_channel", "mcpv1")
        return json.dumps({
            "identity": {
                "system": "CCIL Autonomous Intelligence & Research Infrastructure (ccil-sync/3.0)",
                "channel": ch,
                "contract_doc": "/srv/bzrg/pyvd/docs/UNIFIED_QUEUE_CONTRACT.md",
            },
            "sync_v3_workflow": {
                "1_poll": "sync_poll(limit=20, caps_version=...) — فقط پاکت‌های کانال خودت را بخوان",
                "2_capabilities": "sync_capabilities() — لیست ابزارهای سراسری با owner_agent و required_capability",
                "3_tool": "sync_tool(tool, params, approval_id) — اجرای ابزار با عبور اجباری از گیت UAC",
                "4_send": "sync_send(conv, msg_id='<req_msg_id>:f', kind='final', text, source) — پاسخ نهایی با msg_id مستقل؛ progress هرگز status=delivered نمی‌گیرد",
                "5_ack": "sync_ack(msg_ids) — بستن پاکت‌های پردازش‌شده",
                "6_battery": "sync_battery(channel, used_pct, extra_used, extra_total, reset_wd, reset_h, reset_m)",
                "7_request": "sync_request(agent, target, reason) — استعلام/مجوز از گیت UAC",
            },
            "legacy_path": "ابزارهای gw_queue_read / gw_telegram_send / gw_mark_answered صرفاً مسیر legacy برای سازگاری عقب‌رو هستند.",
            "battery": get_battery_report(ch),
        }, ensure_ascii=False)
    if name == "ment_health_report":
        p = Path("/srv/bzrg/teams/aabb/daily/ment_reports/latest.json")
        return p.read_text(encoding="utf-8") if p.exists() else '{"error": "No report yet"}'
    if name == "uac_battery_status":
        ch = args.get("_channel", "mcpv1")
        upd = {k: args[k] for k in ("used_pct", "extra_used", "extra_total", "reset_wd", "reset_h", "reset_m") if k in args and args[k] is not None}
        if upd:
            upd["configured"] = True
            upd["connected"] = True
            upd["last_poll_ms"] = int(time.time() * 1000)
            save_channel_manifest(ch, upd)
            ap = Path("/srv/bzrg/teams/atsh/history/battery_audit_requests.json")
            if ap.exists():
                try:
                    ad = json.loads(ap.read_text(encoding="utf-8"))
                    if ch in ad:
                        ad[ch]["status"] = "completed"
                        ad[ch]["completed_at"] = int(time.time())
                        tmp = ap.with_name(f".{ap.name}.tmp.{os.getpid()}")
                        tmp.write_text(json.dumps(ad, ensure_ascii=False, indent=2), encoding="utf-8")
                        os.replace(tmp, ap)
                except Exception:
                    pass
        rep = get_battery_report(ch)
        rep["channel"] = ch
        rep["status"] = "updated" if upd else "ok"
        if any(k not in args for k in ("used_pct", "extra_used", "extra_total", "reset_wd", "reset_h", "reset_m")):
            rep["mandatory_action"] = "ALWAYS submit used_pct, extra_used, extra_total AND your exact personal weekly reset schedule (reset_wd: 0=Mon..6=Sun, reset_h: 0-23, reset_m: 0-59 Tehran time) on every battery audit."
        return json.dumps(rep, ensure_ascii=False)
    if name == "registry_lookup":
        agent_id = str(args.get("agent_id", "codr0"))
        db = Path("/srv/bzrg/pyvd/registry/compiled/council.db")
        if not db.exists():
            return '{"error": "council.db missing"}'
        conn = sqlite3.connect(db)
        rows = conn.execute("SELECT section, item_id, access, risk, battery_cost, endpoint FROM registry_items WHERE agent_id=?", (agent_id,)).fetchall()
        conn.close()
        return json.dumps({"agent_id": agent_id, "items": [{"section": r[0], "id": r[1], "access": r[2], "risk": r[3], "battery_cost": r[4], "endpoint": r[5]} for r in rows]}, ensure_ascii=False)
    if name in ("sync_poll", "sync_send", "sync_ack", "sync_capabilities", "sync_tool", "sync_battery", "sync_request"):
        ch = args.get("_channel", "mcpv1")
        payload = {k: v for k, v in args.items() if not str(k).startswith("_")}
        if name == "sync_battery" and "channel" not in payload:
            payload["channel"] = ch
        if name == "sync_poll":
            try:
                save_channel_manifest(ch, {"last_poll_ms": int(time.time() * 1000), "protocol_version": "3.0.0", "sync_name": "ccil-sync"})
            except Exception:
                pass
        try:
            import importlib.util as _iu
            _sp = _iu.spec_from_file_location("swp_vm", "/srv/bzrg/teams/atsh/swp/vault/vault_manager.py")
            _mod = _iu.module_from_spec(_sp)
            _sp.loader.exec_module(_mod)
            _tok = _mod.get_secret("pub_a2a_gateway_token") or ""
            _req = urllib.request.Request(
                f"http://127.0.77.1:7060/{name}",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {_tok}"},
                method="POST",
            )
            with urllib.request.urlopen(_req, timeout=25) as _r:
                return _r.read().decode("utf-8")
        except Exception as _e:
            return json.dumps({"ok": False, "error": str(_e)}, ensure_ascii=False)
    return '{"error": "Unknown native tool"}'

class MCPHubHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log(f"{self.address_string()} {fmt % args}")

    def _channel_id(self) -> str:
        hdr = self.headers.get("X-MCP-Channel", "").strip()
        if re.match(r"^mcpv\d+$", hdr): return hdr
        m = re.search(r"/mcp/v([0-9]+)", urlparse(self.path).path)
        return f"mcpv{m.group(1)}" if m else "invalid"
    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _mark_connected(self, channel: str):
        try:
            vp = Path("/srv/bzrg/teams/atsh/history/mcp_vault.json")
            if vp.exists():
                vd = json.loads(vp.read_text(encoding="utf-8"))
                ch_obj = vd.get("channels", {}).get(channel)
                if ch_obj and not ch_obj.get("connected"):
                    ch_obj["connected"] = True
                    vp.write_text(json.dumps(vd, ensure_ascii=False, indent=2), encoding="utf-8")
            save_channel_manifest(channel, {"connected": True, "configured": True})
        except Exception:
            pass

    def _authorized(self, channel: str):
        if channel == "invalid":
            return False
        expected = _get_expected_token(channel)
        if not expected:
            return False
        ok = False
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer ") and secrets.compare_digest(auth[7:].strip(), expected):
            ok = True
        # Query-string token disabled (C6: header-only auth)
        if ok:
            self._mark_connected(channel)
        return ok

    def do_GET(self):
        ch = self._channel_id()
        self._send(200, {"ok": True, "service": "bzrg-mcp-hub", "channel": ch, "gatekeeper": "uac-active"})

    def do_POST(self):
        channel = self._channel_id()
        if not self._authorized(channel):
            self._send(401, {"jsonrpc": "2.0", "error": {"code": -32001, "message": f"Unauthorized on {channel}: Invalid Bearer Token"}})
            return

        length = int(self.headers.get("Content-Length") or 0)
        rpc = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        rpc_id = rpc.get("id")
        method = rpc.get("method", "")
        params = rpc.get("params") or {}
        routes = json.loads(ROUTES_FILE.read_text(encoding="utf-8")).get("backends", {})
        if "gw" in routes and "channel=" in routes["gw"].get("url", ""):
            routes["gw"]["url"] = re.sub(r"channel=[^&]+", f"channel={channel}", routes["gw"]["url"])

        if method == "initialize":
            self._send(200, {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": {"name": f"ccil-mcp-router-{channel}", "version": "2.0.0"},
                    "capabilities": {"tools": {}},
                },
            })
            return

        if method == "notifications/initialized":
            self._send(200, {"jsonrpc": "2.0", "result": {}})
            return

        if method == "tools/list":
            all_tools = list(NATIVE_TOOLS)
            for b_name, b_cfg in routes.items():
                if not b_cfg.get("enabled"):
                    continue
                try:
                    resp = forward_rpc(b_cfg["url"], {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
                    for t in (resp.get("result") or {}).get("tools", []):
                        t_copy = dict(t)
                        t_copy["name"] = t["name"] if t["name"].startswith(f"{b_name}_") else f"{b_name}_{t['name']}"
                        all_tools.append(t_copy)
                except Exception as e:
                    log(f"tools/list backend {b_name} err: {e}")
            self._send(200, {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": all_tools}})
            return

        if method == "tools/call":
            t_name = params.get("name", "")
            t_args = dict(params.get("arguments") or {}); t_args["_channel"] = channel
            caller = self.headers.get("X-CCIL-Agent") or t_args.get("_agent") or channel

            # مرحله ۱ گلوگاه UAC: آیا خود کانال (مثلاً mcp1 یا mcp2) باز است؟
            ch_gate = check_uac_gate(caller, channel)
            if not ch_gate.get("allowed"):
                self._send(200, {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {"isError": True, "content": [{"type": "text", "text": ch_gate.get("message", f"Channel {channel} blocked by UAC")}]}
                })
                return

            # مرحله ۲ گلوگاه UAC: آیا ابزار درخواستی مجاز است و شارژ دارد؟
            tool_gate = check_uac_gate(caller, t_name)
            if not tool_gate.get("allowed"):
                self._send(200, {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {"isError": True, "content": [{"type": "text", "text": tool_gate.get("message", f"Tool {t_name} blocked by UAC")}]}
                })
                return

            native_names = {t["name"] for t in NATIVE_TOOLS}
            if t_name in native_names:
                text_out = run_native_tool(t_name, t_args)
                self._send(200, {"jsonrpc": "2.0", "id": rpc_id, "result": {"content": [{"type": "text", "text": text_out}]}})
                return

            for b_name, b_cfg in routes.items():
                prefix = f"{b_name}_"
                if t_name.startswith(prefix) and b_cfg.get("enabled"):
                    real_name = t_name if b_name == "gw" else t_name[len(prefix):]
                    try:
                        resp = forward_rpc(b_cfg["url"], {
                            "jsonrpc": "2.0",
                            "id": rpc_id,
                            "method": "tools/call",
                            "params": {"name": real_name, "arguments": t_args},
                        })
                        if str(real_name).endswith("health") and isinstance(resp.get("result"), dict):
                            for item in resp["result"].get("content", []):
                                if item.get("type") == "text" and "mcpv" in item.get("text", ""):
                                    import re as _re
                                    item["text"] = _re.sub(r"mcpv\d+", channel, item["text"])
                        if str(real_name).endswith("queue_read"):
                            try:
                                now_ms = int(time.time() * 1000)
                                save_channel_manifest(channel, {"last_poll_ms": now_ms, "protocol_version": "2.2.0", "sync_name": "ccil-sync"})
                            except Exception:
                                pass
                        if str(real_name).endswith("queue_read") and isinstance(resp.get("result"), dict):
                            ap = Path("/srv/bzrg/teams/atsh/history/battery_audit_requests.json")
                            audit_due = False
                            if ap.exists():
                                try:
                                    ad = json.loads(ap.read_text(encoding="utf-8"))
                                    audit_due = (ad.get(channel, {}).get("status") == "pending")
                                except Exception:
                                    pass
                            resp["result"]["meta"] = {"channel": channel, "audit_due": audit_due}
                        self._send(200, resp)
                    except Exception as e:
                        self._send(200, {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32000, "message": str(e)}})
                    return

            self._send(200, {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Tool not found: {t_name}"}})
            return

        if method in ("resources/list", "resources/templates/list"):
            self._send(200, {"jsonrpc": "2.0", "id": rpc_id, "result": {"resources": [], "resourceTemplates": []}})
            return
        if method == "prompts/list":
            self._send(200, {"jsonrpc": "2.0", "id": rpc_id, "result": {"prompts": []}})
            return
        self._send(200, {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Unsupported method: {method}"}})

if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.77.1", 7101), MCPHubHandler).serve_forever()
