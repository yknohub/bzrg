#!/usr/bin/env python3
import hmac, math, importlib.util, json, threading, os, secrets, sqlite3, sys, time, urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/agents")
sys.path.insert(0, "/srv/bzrg/pyvd")
sys.path.insert(0, "/srv/bzrg/pyvd/bzrg-pyvd")

from caps_scanner.scanner import OUT_FILE as REG_OUT, scan_registry

HOST, PORT = "127.0.77.1", 7060
DB_PATH = Path("/srv/bzrg/pyvd/bzrg-pyvd/a2a_bridge/a2a_packets.db")
LOG_PATH = Path("/srv/bzrg/pyvd/logs/a2a_gateway.jsonl")
CH_ROOT = Path("/var/lib/bzrg/.ch")
_LAST_EMPTY_POLL_LOG = 0.0
_LAST_PRUNE_TS = 0.0
FALLBACK_TOKEN_FILE = Path("/run/ccil_a2a_fallback.token")
MAX_PLAUSIBLE_EXTRA_TOTAL = 1_000_000_000


def _log(level: str, event: str, **fields):
    try:
        rec = {"ts": datetime.now(timezone.utc).isoformat(), "level": level, "event": event, **fields}
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _touch_last_activity(channel: str) -> int:
    ts = int(time.time())
    p = CH_ROOT / channel / "last_activity.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(str(ts))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)
    return ts


_GW_TOK_CACHE = {"ts": 0.0, "mtime": 0.0, "tok": ""}
def _get_gateway_token() -> str:
    now = time.time()
    vf = Path("/srv/bzrg/teams/atsh/swp/vault/.vault.enc")
    mt = vf.stat().st_mtime if vf.exists() else 0.0
    if now - _GW_TOK_CACHE["ts"] < 60 and mt == _GW_TOK_CACHE["mtime"] and _GW_TOK_CACHE["tok"]:
        return _GW_TOK_CACHE["tok"]
    t = _get_gateway_token_uncached()
    _GW_TOK_CACHE["ts"] = now; _GW_TOK_CACHE["mtime"] = mt; _GW_TOK_CACHE["tok"] = t
    return t

def _get_gateway_token_uncached() -> str:
    try:
        sp = importlib.util.spec_from_file_location("swp_vm", "/srv/bzrg/teams/atsh/swp/vault/vault_manager.py")
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        tok = mod.get_secret("pub_a2a_gateway_token") or ""
        if tok:
            return tok
    except Exception as e:
        _log("ERROR", "gateway_token_vault_error", error=str(e))
    _log("ERROR", "gateway_token_missing", fallback=str(FALLBACK_TOKEN_FILE))
    try:
        if FALLBACK_TOKEN_FILE.exists():
            t = FALLBACK_TOKEN_FILE.read_text(encoding="utf-8").strip()
            if t:
                return t
        t = secrets.token_hex(24)
        tmp = FALLBACK_TOKEN_FILE.with_name(f".{FALLBACK_TOKEN_FILE.name}.tmp.{os.getpid()}")
        with tmp.open("w", encoding="utf-8") as f:
            f.write(t)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, FALLBACK_TOKEN_FILE)
        return t
    except Exception:
        return ""


def _db():
    conn = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS packets (
            msg_id TEXT PRIMARY KEY,
            conv TEXT DEFAULT '',
            agent TEXT DEFAULT '',
            via TEXT DEFAULT 'secretary',
            kind TEXT DEFAULT 'request',
            payload_json TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            channel TEXT DEFAULT '',
            expires_at TEXT DEFAULT ''
        )
    """)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(packets)").fetchall()}
    if "channel" not in cols:
        conn.execute("ALTER TABLE packets ADD COLUMN channel TEXT DEFAULT ''")
    if "expires_at" not in cols:
        conn.execute("ALTER TABLE packets ADD COLUMN expires_at TEXT DEFAULT ''")
    return conn


_BOT_REG_CACHE = {"ts": 0.0, "data": {}}

def _load_bot_registry() -> dict:
    now = time.time()
    if now - _BOT_REG_CACHE["ts"] < 60.0 and _BOT_REG_CACHE["data"]:
        return _BOT_REG_CACHE["data"]
    reg_p = Path("/srv/bzrg/pyvd/bots_core/registry.json")
    if reg_p.exists():
        try:
            _BOT_REG_CACHE["data"] = json.loads(reg_p.read_text(encoding="utf-8"))
            _BOT_REG_CACHE["ts"] = now
        except Exception:
            pass
    return _BOT_REG_CACHE["data"]

def _write_outbox_file(msg_id: str, payload: dict) -> str:
    out_dir = Path("/srv/bzrg/teams/atsh/history/outbox")
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_id = "".join(c for c in str(msg_id or f"out_{int(time.time()*1000)}") if c.isalnum() or c in ("_", "-"))
    p = out_dir / f"{safe_id}.json"
    tmp = out_dir / f".{safe_id}.tmp.{os.getpid()}"
    with tmp.open("w", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False, indent=2))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)
    return str(p)

def _bot_token_for_name(bot_name: str) -> str:
    bot_name = {"blendr": "blendr-bot"}.get(bot_name.lower(), bot_name)
    reg = _load_bot_registry()
    entry = reg.get(bot_name) if isinstance(reg, dict) else None
    if isinstance(entry, dict) and entry.get("token_env"):
        ep = Path(entry["token_env"])
        if ep.exists():
            for line in ep.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.strip().startswith(("BOT_TOKEN=", "UAC_BOT_TOKEN=")):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    env_p = Path("/srv/bzrg/bots") / bot_name / ".env"
    if env_p.exists():
        for line in env_p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith("BOT_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    svc_p = Path(f"/etc/systemd/system/ccil-{bot_name}.service")
    if svc_p.exists():
        for line in svc_p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if "BOT_TOKEN=" in line:
                return line.split("BOT_TOKEN=", 1)[1].strip().strip('"').strip("'")
    return ""


def _deliver_to_telegram(conv: str, text: str, source: str = "متخصص", msg_id_ref: str = "") -> dict:
    bot_name, chat_id = "codr-bot", 274004907
    if ":" in conv:
        b, c = conv.split(":", 1)
        bot_name = b.strip() or "codr-bot"
        if c.strip().lstrip("-").isdigit():
            chat_id = int(c.strip())
    tok = _bot_token_for_name(bot_name)
    if not tok:
        out_p = _write_outbox_file(msg_id_ref or f"out_{int(time.time()*1000)}", {"bot": bot_name, "conv": conv, "source": source, "text": text, "adapter": "file"})
        try:
            if "/srv/bzrg/teams/atsh/uac" not in sys.path:
                sys.path.insert(0, "/srv/bzrg/teams/atsh/uac")
            from funcs.notif_ledger import log_notification
            log_notification("a2a-gateway", f"تحویل فایل جایگزین برای بات ناشناخته: {bot_name}", f"مسیر: {out_p}", urgency="info")
        except Exception:
            pass
        return {"delivered": True, "adapter": "file", "outbox": out_p}
    ok_all = True
    for chunk in [text[i:i+3900] for i in range(0, len(text), 3900)] or ["(خالی)"]:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            data=json.dumps({"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            res = json.loads(urllib.request.urlopen(req, timeout=12).read().decode("utf-8"))
            if not res.get("ok"):
                ok_all = False
        except Exception as e:
            ok_all = False
            _log("ERROR", "tg_deliver_failed", bot=bot_name, error=str(e))
    if ok_all:
        try:
            from session_hub import get_or_create_session, append_message
            ses = get_or_create_session(bot_name, text)
            append_message(ses["session_id"], source or "متخصص", text)
        except Exception:
            pass
    if ok_all and msg_id_ref:
        try:
            c2 = _db()
            c2.execute("BEGIN IMMEDIATE")
            c2.execute("UPDATE packets SET status='delivered', updated_at=? WHERE msg_id=?", (datetime.now(timezone.utc).isoformat(), msg_id_ref))
            c2.commit()
            c2.close()
        except Exception:
            pass

    return {"delivered": ok_all, "bot": bot_name, "chat_id": chat_id}


def _load_caps() -> dict:
    if not REG_OUT.exists():
        return scan_registry()
    try:
        data = json.loads(REG_OUT.read_text(encoding="utf-8"))
        if "capabilities" not in data:
            return scan_registry()
        return data
    except Exception:
        return scan_registry()


def _resolve_global_tool(tool_or_cap: str, caps: dict) -> tuple[str, str]:
    q = (tool_or_cap or "").strip()
    if not q:
        return "", ""
    mmap = caps.get("manifest_map") or {}
    if q in mmap:
        t = mmap[q]
        parts = t.split("/")
        return t, (f"{parts[0]}/{parts[1]}" if len(parts) == 3 else "system")
    if len(q.split("/")) == 3:
        parts = q.split("/")
        return q, f"{parts[0]}/{parts[1]}"
    for c in caps.get("capabilities", []):
        if c.get("required_capability") == q or c.get("tool") == q or c.get("target") == q:
            return c.get("target", ""), c.get("owner_agent", "")
    for ag_key, info in caps.get("agents", {}).items():
        for t in info.get("tools", []):
            t_name = t.get("name") if isinstance(t, dict) else str(t)
            if t_name == q:
                return f"{ag_key}/{t_name}", ag_key
    return "", ""


def _check_uac_gate(owner_agent: str, tool_name: str, target: str, approval_id: str = "") -> dict:
    ag_short = owner_agent.split("/")[-1] if owner_agent else "codr"
    req = urllib.request.Request(
        "http://127.0.77.1:7010/uac/gate",
        data=json.dumps({
            "agent": ag_short,
            "tool": tool_name,
            "target": target,
            "approval_id": approval_id,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))



def prune_packets(days: int = 7) -> dict:
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    cutoff = (now - timedelta(days=days)).isoformat()
    conn = _db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        c1 = conn.execute("DELETE FROM packets WHERE status IN ('delivered','acked','rejected','poison') AND updated_at < ?", (cutoff,)).rowcount or 0
        c2 = conn.execute("DELETE FROM packets WHERE status='pending' AND expires_at != '' AND expires_at IS NOT NULL AND expires_at < ?", (now_iso,)).rowcount or 0
        conn.commit()
        return {"ok": True, "pruned_old": c1, "pruned_expired": c2}
    except Exception as e:
        conn.rollback()
        return {"ok": False, "error": str(e)}
    finally:
        conn.close()

class GatewayHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _valid_internal_token(self) -> bool:
        got = (self.headers.get("X-Internal-Token") or "").strip()
        if not got:
            return False
        candidates = []
        try:
            import importlib.util as _ilu
            _sp = _ilu.spec_from_file_location("swp_vm_auth", "/srv/bzrg/teams/atsh/swp/vault/vault_manager.py")
            _vm = _ilu.module_from_spec(_sp)
            _sp.loader.exec_module(_vm)
            for k in ("pub_registry_token", "pub_a2a_gateway_token"):
                v = _vm.get_secret(k)
                if v:
                    candidates.append(v)
        except Exception:
            pass
        env_ur = Path("/srv/bzrg/teams/atsh/uac/user-registry/.env")
        if env_ur.exists():
            for line in env_ur.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.strip().startswith("REGISTRY_TOKEN="):
                    candidates.append(line.split("=", 1)[1].strip().strip('"').strip("'"))
        return any(hmac.compare_digest(got, c) for c in candidates if c)

    def _authorized(self) -> bool:
        expected = _get_gateway_token()
        auth = (self.headers.get("Authorization") or "").strip()
        if expected and auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), expected):
            return True
        if self._valid_internal_token():
            return True
        return False

    def do_GET(self):
        if self.path.rstrip("/") == "/health":
            self._send(200, {"ok": True, "service": "bzrg-a2a-gateway", "port": PORT})
            return
        self._send(404, {"ok": False, "error": "not_found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        if not self._authorized():
            _log("WARN", "unauthorized", path=path)
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        try:
            ln = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
        except Exception:
            self._send(400, {"ok": False, "error": "invalid_json"})
            return

        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            if path == "/sync_poll":
                global _LAST_PRUNE_TS
                if time.time() - _LAST_PRUNE_TS >= 21600:
                    prune_packets()
                    _LAST_PRUNE_TS = time.time()
                limit = max(1, min(50, int(body.get("limit", 10))))
                caps = _load_caps()
                conn = _db()
                try:
                    ch_filter = str(body.get("channel") or "").strip()
                    if ch_filter:
                        rows = conn.execute("SELECT * FROM packets WHERE status='pending' AND (channel='' OR channel IS NULL OR channel=?) AND (expires_at='' OR expires_at IS NULL OR expires_at > ?) ORDER BY created_at ASC LIMIT ?", (ch_filter, now_iso, limit)).fetchall()
                    else:
                        rows = conn.execute("SELECT * FROM packets WHERE status='pending' AND (expires_at='' OR expires_at IS NULL OR expires_at > ?) ORDER BY created_at ASC LIMIT ?", (now_iso, limit)).fetchall()
                    items = []
                    for r in rows:
                        try:
                            pl = json.loads(r["payload_json"])
                            items.append({"msg_id": r["msg_id"], "conv": r["conv"], "agent": r["agent"], "via": r["via"], "kind": r["kind"], "payload": pl})
                        except Exception:
                            _log("WARN", "corrupt_packet_skipped", msg_id=r["msg_id"])
                finally:
                    conn.close()
                global _LAST_EMPTY_POLL_LOG
                if len(items) > 0 or (time.time() - _LAST_EMPTY_POLL_LOG) >= 600:
                    _log("INFO", "sync_poll", count=len(items))
                    if len(items) == 0:
                        _LAST_EMPTY_POLL_LOG = time.time()
                poll_ms = int(time.time() * 1000)
                if ch_filter:
                    try:
                        if "/srv/bzrg/teams/atsh/uac" not in sys.path:
                            sys.path.insert(0, "/srv/bzrg/teams/atsh/uac")
                        from funcs import battery_tehran as _bt
                        _bt.save_channel_manifest(ch_filter, {"last_poll_ms": poll_ms, "connected": True})
                    except Exception:
                        pass
                nxt_hint = 15 if len(items) > 0 else 60
                self._send(200, {"ok": True, "items": items, "pending_count": len(items), "last_poll_ms": poll_ms, "caps_version": caps.get("caps_version", ""), "next_poll_hint": nxt_hint})
                return

            if path == "/sync_send":
                origin = str(body.get("origin") or "tg:codr-bot").strip()
                if origin in ("cli", "api") and not self._valid_internal_token():
                    _log("WARN", "unauthorized_origin", origin=origin)
                    self._send(401, {"ok": False, "error": "unauthorized_internal_token"})
                    return
                msg_id = str(body.get("msg_id") or f"a2a_{int(time.time()*1000)}_{secrets.token_hex(3)}")
                conv = str(body.get("conv") or "")
                agent = str(body.get("agent") or "muss/codr")
                via = str(body.get("via") or "secretary")
                kind = str(body.get("kind") or "final")
                ctl = str(body.get("ctl") or "").strip().lower()
                status = "progress" if kind == "progress" else ("pending" if kind in ("request", "control") else ("queued" if (kind == "final" and body.get("text")) else "delivered"))

                ch = ""
                if ctl == "new_packet":
                    ch = str(body.get("channel") or "").strip()
                    if not ch:
                        self._send(400, {"ok": False, "error": "missing_channel"})
                        return
                    act_ts = _touch_last_activity(ch)
                    _log("INFO", "new_packet", ctl="new_packet", channel=ch, last_activity=act_ts, msg_id=msg_id)
                elif ctl == "wakeup":
                    _log("INFO", "wakeup", ctl="wakeup", channel=str(body.get("channel") or ""), msg_id=msg_id)

                conn = _db()
                already_delivered = False
                downgrade_skip = False
                prev_status = ""
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    prev = conn.execute("SELECT status, payload_json FROM packets WHERE msg_id=?", (msg_id,)).fetchone()
                    prev_kind = ""
                    if prev:
                        prev_status = str(prev["status"] or "")
                    if prev and prev["payload_json"]:
                        try:
                            prev_kind = str(json.loads(prev["payload_json"]).get("kind") or "")
                        except Exception:
                            prev_kind = ""
                    if prev and prev_status in ("delivered", "queued") and prev_kind == "final" and kind == "final":
                        already_delivered = True
                    elif prev and prev_status in ("delivered", "queued") and prev_kind == "final" and kind == "progress":
                        downgrade_skip = True
                    else:
                        conn.execute(
                            "INSERT INTO packets (msg_id, conv, agent, via, kind, payload_json, status, created_at, updated_at, channel, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(msg_id) DO UPDATE SET conv=excluded.conv, agent=excluded.agent, via=excluded.via, kind=excluded.kind, payload_json=excluded.payload_json, status=excluded.status, updated_at=excluded.updated_at, channel=excluded.channel, expires_at=excluded.expires_at",
                            (msg_id, conv, agent, via, kind, json.dumps(body, ensure_ascii=False), status, now_iso, now_iso, str(body.get("channel") or ""), (datetime.fromtimestamp(time.time()+21600, timezone.utc).isoformat() if status == "pending" else ""))
                        )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                finally:
                    conn.close()
                if already_delivered:
                    _log("INFO", "sync_send_idempotent_skip", msg_id=msg_id, agent=agent)
                    self._send(200, {"ok": True, "msg_id": msg_id, "status": prev_status, "idempotent_skip": True})
                    return
                if downgrade_skip:
                    _log("INFO", "sync_send_downgrade_prevented", msg_id=msg_id, agent=agent, prev_status=prev_status)
                    self._send(200, {"ok": True, "msg_id": msg_id, "status": prev_status, "downgrade_prevented": True})
                    return
                tg_res = {}
                if origin in ("cli", "api"):
                    out_p = _write_outbox_file(msg_id, {"msg_id": msg_id, "origin": origin, "conv": conv, "agent": agent, "kind": kind, "text": body.get("text", ""), "adapter": "file"})
                    tg_res = {"adapter": "file", "outbox": out_p}
                elif kind == "final" and body.get("text"):
                    threading.Thread(target=_deliver_to_telegram, args=(conv, str(body.get("text")), str(body.get("source") or "متخصص"), msg_id), daemon=True).start()
                    tg_res = {"queued": True}
                _log("INFO", "sync_send", msg_id=msg_id, agent=agent, kind=kind, ctl=ctl or None, tg=tg_res)
                self._send(200, {"ok": True, "msg_id": msg_id, "status": status, "telegram": tg_res})
                return

            if path == "/sync_ack":
                msg_ids = body.get("msg_ids") or ([body["msg_id"]] if body.get("msg_id") else [])
                st = str(body.get("status") or "acked")
                if st not in ("acked", "rejected", "poison"):
                    self._send(400, {"ok": False, "error": "invalid_ack_status"})
                    return
                conn = _db()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    updated_cnt = 0
                    for mid in msg_ids:
                        cur = conn.execute(
                            "UPDATE packets SET status=?, updated_at=? WHERE msg_id=? AND status IN ('pending', 'progress')",
                            (st, now_iso, str(mid)),
                        )
                        updated_cnt += cur.rowcount
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                finally:
                    conn.close()
                _log("INFO", "sync_ack", count=len(msg_ids), status=st)
                self._send(200, {"ok": True, "acked": updated_cnt, "status": st})
                return

            if path == "/sync_capabilities":
                caps = _load_caps()
                _log("INFO", "sync_capabilities", caps_version=caps.get("caps_version", ""), total_caps=len(caps.get("capabilities", [])))
                self._send(200, {"ok": True, **caps})
                return

            if path == "/sync_tool":
                m_name = str(body.get("tool") or body.get("required_capability") or "").strip()
                caps = _load_caps()
                target, owner_agent = _resolve_global_tool(m_name, caps)
                params = body.get("params") or {}
                parts = target.split("/") if target else []
                if len(parts) == 3:
                    approval_id = str(body.get("approval_id", ""))
                    gate_dec = _check_uac_gate(owner_agent, parts[2], target, approval_id)
                    if not gate_dec.get("allowed"):
                        _log("WARN", "sync_tool_denied", tool=m_name, target=target, owner_agent=owner_agent, gate=gate_dec)
                        self._send(403, {"ok": False, "error": "uac_gate_denied", "target": target, "owner_agent": owner_agent, "gate": gate_dec})
                        return
                    from loader import run_agent_tool
                    res = run_agent_tool(parts[0], parts[1], parts[2], params, approval_id=approval_id)
                    _log("INFO", "sync_tool", tool=m_name, target=target, owner_agent=owner_agent, ok=res.get("ok"))
                    self._send(200, {"ok": bool(res.get("ok")), "target": target, "owner_agent": owner_agent, "result": res})
                    return
                self._send(404, {"ok": False, "error": f"unknown_manifest_tool: {m_name}"})
                return

            if path == "/sync_battery":
                ch = str(body.get("channel") or "").strip()
                if not ch:
                    self._send(400, {"ok": False, "error": "missing_channel"}); return
                if "/srv/bzrg/teams/atsh/uac" not in sys.path:
                    sys.path.insert(0, "/srv/bzrg/teams/atsh/uac")
                from funcs import battery_tehran as bt
                upd = {}
                for k in ("reset_wd", "reset_h", "reset_m"):
                    if k in body and body[k] is not None:
                        upd[k] = body[k]

                if "used_pct" in body and body["used_pct"] is not None:
                    raw_pct = body["used_pct"]
                    if not isinstance(raw_pct, bool) and isinstance(raw_pct, (int, float)) and math.isfinite(raw_pct) and 0 <= raw_pct <= 100:
                        upd["used_pct"] = raw_pct
                    else:
                        _log("WARN", "sync_battery_rejected", channel=ch, field="used_pct", value=raw_pct, reason="must_be_number_0_to_100")

                has_eu = "extra_used" in body and body["extra_used"] is not None
                has_et = "extra_total" in body and body["extra_total"] is not None
                if has_eu or has_et:
                    raw_eu = body.get("extra_used")
                    raw_et = body.get("extra_total")
                    eu_ok = has_eu and not isinstance(raw_eu, bool) and isinstance(raw_eu, (int, float)) and math.isfinite(raw_eu) and raw_eu >= 0
                    et_ok = has_et and not isinstance(raw_et, bool) and isinstance(raw_et, (int, float)) and math.isfinite(raw_et) and raw_et >= 0
                    if not (eu_ok and et_ok):
                        _log("WARN", "sync_battery_rejected", channel=ch, field="extra_used/extra_total", value={"extra_used": raw_eu, "extra_total": raw_et}, reason="both_must_be_non_negative_numbers")
                    elif raw_et > MAX_PLAUSIBLE_EXTRA_TOTAL:
                        _log("WARN", "sync_battery_rejected", channel=ch, field="extra_used/extra_total", value={"extra_used": raw_eu, "extra_total": raw_et}, reason=f"extra_total_exceeds_{MAX_PLAUSIBLE_EXTRA_TOTAL}")
                    elif raw_eu > raw_et:
                        _log("WARN", "sync_battery_rejected", channel=ch, field="extra_used/extra_total", value={"extra_used": raw_eu, "extra_total": raw_et}, reason="extra_used_exceeds_extra_total")
                    else:
                        upd["extra_used"] = raw_eu
                        upd["extra_total"] = raw_et

                if upd:
                    upd["last_poll_ms"] = int(time.time() * 1000)
                    upd["connected"] = True
                    bt.save_channel_manifest(ch, upd)
                rep = bt.get_battery_report(ch)
                _log("INFO", "sync_battery", channel=ch, updated=bool(upd))
                self._send(200, {"ok": True, "battery": rep})
                return

            if path == "/sync_request":
                req = urllib.request.Request("http://127.0.77.1:7010/uac/gate", data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=5) as r:
                    dec = json.loads(r.read().decode("utf-8"))
                _log("INFO", "sync_request", agent=body.get("agent"), allowed=dec.get("allowed"))
                self._send(200, dec)
                return

            self._send(404, {"ok": False, "error": "unknown_method"})
        except Exception as e:
            _log("ERROR", "gateway_exception", path=path, error=str(e))
            self._send(500, {"ok": False, "error": str(e)})


if __name__ == "__main__":
    _log("INFO", "gateway_started", port=PORT)
    ThreadingHTTPServer((HOST, PORT), GatewayHandler).serve_forever()
