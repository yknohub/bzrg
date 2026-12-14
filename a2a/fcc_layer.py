#!/usr/bin/env python3
"""Lightweight FCC-inspired proxy layer in front of 9router (127.0.77.1:7800).
Provides hot-reload config, tier model routing, reasoning-effort injection,
numbered multi-API key failover, concurrency/RPM limits, and RTK/Headroom-style
tool-output compaction with SSE streaming preserved.
"""
import json, os, re, threading, time, urllib.error, urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CFG_PATH = Path("/srv/bzrg/a2a/fcc_config.json")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
MULTI_NL_RE = re.compile(r"\n{3,}")

_state_lock = threading.Lock()
_cfg_cache = {"mtime": -1.0, "data": {}}
_key_idx = 0
_req_times = deque()
_sem = threading.Semaphore(8)
_stats = {
    "started_at": int(time.time()),
    "requests": 0,
    "retries": 0,
    "key_rotations": 0,
    "compacted_messages": 0,
    "chars_saved": 0,
    "rate_limited": 0,
}

def load_cfg() -> dict:
    global _sem
    try:
        mt = CFG_PATH.stat().st_mtime
        if mt != _cfg_cache["mtime"]:
            data = json.loads(CFG_PATH.read_text(encoding="utf-8"))
            _cfg_cache["mtime"] = mt
            _cfg_cache["data"] = data
            mc = max(1, int(data.get("max_concurrency", 8)))
            _sem = threading.Semaphore(mc)
    except Exception:
        pass
    return _cfg_cache["data"]

def compact_text(txt: str, max_chars: int) -> tuple[str, int]:
    if not isinstance(txt, str) or len(txt) < 400:
        return txt, 0
    orig_len = len(txt)
    cleaned = ANSI_RE.sub("", txt)
    cleaned = MULTI_NL_RE.sub("\n\n", cleaned)
    if max_chars > 400 and len(cleaned) > max_chars:
        head = int(max_chars * 0.65)
        tail = int(max_chars * 0.25)
        omitted = len(cleaned) - head - tail
        cleaned = f"{cleaned[:head]}\n\n...[compacted {omitted} chars by bzrg-fcc-layer]...\n\n{cleaned[-tail:]}"
    saved = max(0, orig_len - len(cleaned))
    return cleaned, saved

def compact_payload(body: dict, max_chars: int) -> tuple[int, int]:
    compacted_msgs = 0
    saved_total = 0
    msgs = body.get("messages")
    if not isinstance(msgs, list):
        return 0, 0
    for m in msgs:
        if not isinstance(m, dict):
            continue
        role = m.get("role", "")
        if role not in ("tool", "function", "user"):
            continue
        limit = max_chars if role in ("tool", "function") else max_chars * 2
        content = m.get("content")
        if isinstance(content, str):
            new_c, s = compact_text(content, limit)
            if s > 0:
                m["content"] = new_c
                compacted_msgs += 1
                saved_total += s
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                    new_c, s = compact_text(part["text"], limit)
                    if s > 0:
                        part["text"] = new_c
                        compacted_msgs += 1
                        saved_total += s
    return compacted_msgs, saved_total

def resolve_tier(cfg: dict, requested_model: str, effort_hdr: str) -> tuple[list[str], str]:
    tiers = cfg.get("tiers", {})
    key = (requested_model or "").strip().lower()
    if key in tiers:
        t = tiers[key]
        models = list(t.get("models") or [])
        effort = effort_hdr or t.get("effort") or cfg.get("default_effort", "from_client")
        return models, effort
    return ([requested_model] if requested_model else ["oc/deepseek-v4.1-flash-free"]), (effort_hdr or cfg.get("default_effort", "from_client"))

def apply_effort(body: dict, effort: str):
    e = (effort or "from_client").strip().lower()
    if e in ("", "from_client", "inherit"):
        return
    if e == "off":
        body.pop("reasoning_effort", None)
        body["reasoning"] = {"enabled": False}
    elif e in ("low", "medium", "high"):
        body["reasoning_effort"] = e

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *args):
        pass

    def _send_json(self, code: int, obj: dict):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        cfg = load_cfg()
        p = self.path.split("?", 1)[0].rstrip("/")
        if p == "/health":
            self._send_json(200, {
                "ok": True,
                "service": "bzrg-fcc-layer",
                "upstream": cfg.get("upstream_base"),
                "tiers": sorted(cfg.get("tiers", {}).keys()),
                "keys_configured": len(cfg.get("api_keys") or []),
            })
            return
        if p == "/stats":
            with _state_lock:
                snap = dict(_stats)
                snap["est_tokens_saved"] = snap["chars_saved"] // 4
            self._send_json(200, snap)
            return
        self._proxy(b"")

    def do_POST(self):
        ln = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(ln) if ln > 0 else b""
        self._proxy(raw)

    def _proxy(self, raw: bytes):
        global _key_idx
        cfg = load_cfg()
        rpm = int(cfg.get("rpm_limit", 120))
        now = time.time()
        with _state_lock:
            while _req_times and now - _req_times[0] > 60.0:
                _req_times.popleft()
            if rpm > 0 and len(_req_times) >= rpm:
                _stats["rate_limited"] += 1
                self._send_json(429, {"error": {"message": "bzrg-fcc-layer rpm_limit exceeded"}})
                return
            _req_times.append(now)
            _stats["requests"] += 1

        if not _sem.acquire(timeout=30):
            with _state_lock:
                _stats["rate_limited"] += 1
            self._send_json(429, {"error": {"message": "bzrg-fcc-layer max_concurrency reached"}})
            return

        try:
            upstream = cfg.get("upstream_base", "http://127.0.77.1:7800").rstrip("/")
            keys = list(cfg.get("api_keys") or [])
            incoming_auth = self.headers.get("Authorization", "")
            if not keys:
                keys = [incoming_auth.replace("Bearer ", "").strip() if incoming_auth.startswith("Bearer ") else ""]

            is_json = False
            body = {}
            if raw and self.command == "POST":
                try:
                    body = json.loads(raw.decode("utf-8"))
                    if isinstance(body, dict):
                        is_json = True
                except Exception:
                    pass

            if is_json:
                cm, sv = compact_payload(body, int(cfg.get("max_tool_chars", 6000)))
                if sv > 0:
                    with _state_lock:
                        _stats["compacted_messages"] += cm
                        _stats["chars_saved"] += sv
                effort_hdr = self.headers.get("X-BZRG-Effort", "")
                models, eff = resolve_tier(cfg, str(body.get("model", "")), effort_hdr)
                apply_effort(body, eff)
            else:
                models = [None]

            last_err = (502, b'{"error":{"message":"upstream_unreachable"}}', "application/json")
            for mi, mdl in enumerate(models):
                for ki in range(len(keys)):
                    with _state_lock:
                        idx = (_key_idx + ki) % len(keys)
                    tok = keys[idx]
                    send_bytes = raw
                    if is_json:
                        bcopy = dict(body)
                        if mdl:
                            bcopy["model"] = mdl
                        send_bytes = json.dumps(bcopy, ensure_ascii=False).encode("utf-8")

                    url = f"{upstream}{self.path}"
                    req = urllib.request.Request(url, data=send_bytes if self.command == "POST" else None, method=self.command)
                    req.add_header("Content-Type", self.headers.get("Content-Type", "application/json"))
                    if tok:
                        req.add_header("Authorization", f"Bearer {tok}")
                    elif incoming_auth:
                        req.add_header("Authorization", incoming_auth)

                    try:
                        resp = urllib.request.urlopen(req, timeout=120)
                        ctype = resp.headers.get("Content-Type", "application/json")
                        self.send_response(resp.status)
                        self.send_header("Content-Type", ctype)
                        self.send_header("X-BZRG-Model-Used", str(mdl or ""))
                        if "text/event-stream" in ctype.lower():
                            self.send_header("Cache-Control", "no-cache")
                            self.end_headers()
                            while True:
                                chunk = resp.read(4096)
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                self.wfile.flush()
                        else:
                            data_out = resp.read()
                            self.send_header("Content-Length", str(len(data_out)))
                            self.end_headers()
                            self.wfile.write(data_out)
                        resp.close()
                        with _state_lock:
                            _key_idx = idx
                        return
                    except urllib.error.HTTPError as e:
                        err_body = e.read()
                        last_err = (e.code, err_body, e.headers.get("Content-Type", "application/json"))
                        if e.code in (401, 403, 429, 500, 502, 503, 504):
                            with _state_lock:
                                _stats["retries"] += 1
                                if len(keys) > 1:
                                    _stats["key_rotations"] += 1
                            continue
                        break
                    except Exception as e:
                        last_err = (502, json.dumps({"error": {"message": str(e)}}).encode(), "application/json")
                        with _state_lock:
                            _stats["retries"] += 1
                        continue

            code, err_b, err_ct = last_err
            self.send_response(code)
            self.send_header("Content-Type", err_ct)
            self.send_header("Content-Length", str(len(err_b)))
            self.end_headers()
            self.wfile.write(err_b)
        finally:
            _sem.release()

if __name__ == "__main__":
    c = load_cfg()
    host = c.get("listen_host", "127.0.77.1")
    port = int(c.get("listen_port", 7820))
    ThreadingHTTPServer((host, port), Handler).serve_forever()
