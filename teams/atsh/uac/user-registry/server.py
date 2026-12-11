#!/usr/bin/env python3
import hmac, json, os, sqlite3, threading, time, urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DB_PATH = Path("/srv/bzrg/teams/atsh/history/users.db")
LOG_PATH = Path("/srv/bzrg/teams/atsh/logs/user_registry.jsonl")
REG_TOKEN = os.environ.get("REGISTRY_TOKEN", "")
DEFAULT_QUOTA = 20
DEFAULT_AUTO_APPROVE_MIN = 0

def _notify_uac(title: str, detail: str):
    try:
        payload = json.dumps({"agent": "user-registry", "category": "error", "title": title, "detail": detail}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request("http://127.0.77.1:7010/uac/notify", data=payload, headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=2).read()
    except Exception:
        pass

def log_event(level: str, event: str, **fields):
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.now(timezone.utc).isoformat(), "level": level, "event": event, **fields}
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass

def today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

def get_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            tg_id INTEGER PRIMARY KEY,
            username TEXT DEFAULT '',
            first_name TEXT DEFAULT '',
            role TEXT DEFAULT 'public',
            status TEXT DEFAULT 'pending',
            quota_daily INTEGER DEFAULT 20,
            quota_used INTEGER DEFAULT 0,
            last_reset_date TEXT DEFAULT '',
            created_at INTEGER DEFAULT 0,
            approved_at INTEGER DEFAULT 0,
            auto_approve_at INTEGER DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS registry_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)
    conn.execute("INSERT OR IGNORE INTO registry_settings (key, value) VALUES ('auto_approve_minutes', ?)", (str(DEFAULT_AUTO_APPROVE_MIN),))
    conn.execute("INSERT OR IGNORE INTO registry_settings (key, value) VALUES ('default_quota', ?)", (str(DEFAULT_QUOTA),))
    return conn

def _get_setting_int(conn, key: str, fallback: int) -> int:
    row = conn.execute("SELECT value FROM registry_settings WHERE key=?", (key,)).fetchone()
    try:
        return int(row["value"]) if row else fallback
    except Exception:
        return fallback

def _ensure_daily_reset_in_tx(conn, row):
    td = today_utc()
    if row["last_reset_date"] != td:
        conn.execute("UPDATE users SET quota_used=0, last_reset_date=? WHERE tg_id=?", (td, row["tg_id"]))
        return conn.execute("SELECT * FROM users WHERE tg_id=?", (row["tg_id"],)).fetchone()
    return row

def run_auto_approve_tick() -> int:
    now = int(time.time())
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if _get_setting_int(conn, "auto_approve_minutes", DEFAULT_AUTO_APPROVE_MIN) <= 0:
            conn.commit()
            return 0
        rows = conn.execute(
            "SELECT tg_id FROM users WHERE status='pending' AND auto_approve_at > 0 AND auto_approve_at <= ?",
            (now,)
        ).fetchall()
        if not rows:
            conn.commit()
            return 0
        def_q = _get_setting_int(conn, "default_quota", DEFAULT_QUOTA)
        td = today_utc()
        for r in rows:
            conn.execute(
                "UPDATE users SET status='active', approved_at=?, quota_daily=CASE WHEN quota_daily<=0 THEN ? ELSE quota_daily END, last_reset_date=? WHERE tg_id=? AND status='pending'",
                (now, def_q, td, r["tg_id"])
            )
            log_event("INFO", "auto_approved", tg_id=r["tg_id"])
        conn.commit()
        return len(rows)
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        log_event("ERROR", "auto_approve_error", error=str(e))
        _notify_uac("User Registry Auto-Approve Error", str(e))
        return 0
    finally:
        conn.close()

def _auto_approve_loop():
    while True:
        run_auto_approve_tick()
        time.sleep(60)

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        if not REG_TOKEN:
            return False
        hdr = (self.headers.get("X-Internal-Token") or "").strip()
        return hmac.compare_digest(hdr, REG_TOKEN)

    def _read_json(self) -> dict:
        ln = int(self.headers.get("Content-Length") or 0)
        if ln <= 0:
            return {}
        return json.loads(self.rfile.read(ln).decode("utf-8"))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)

        if path == "/health":
            self._send(200, {"ok": True, "service": "user-registry", "port": 7040})
            return

        if not self._authorized():
            self._send(401, {"ok": False, "error": "unauthorized"})
            return

        if path == "/check":
            raw_id = (qs.get("tg_id") or [""])[0].strip()
            if not raw_id.lstrip("-").isdigit():
                self._send(400, {"ok": False, "error": "invalid_tg_id"})
                return
            tg_id = int(raw_id)
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,)).fetchone()
                if not row:
                    conn.commit()
                    self._send(404, {"allowed": False, "status": "not_found", "quota_remaining": 0})
                    return
                row = _ensure_daily_reset_in_tx(conn, row)
                conn.commit()
                rem = max(0, int(row["quota_daily"]) - int(row["quota_used"]))
                allowed = (row["status"] == "active") and (rem > 0 or row["role"] == "admin")
                self._send(200, {
                    "allowed": allowed,
                    "tg_id": tg_id,
                    "status": row["status"],
                    "role": row["role"],
                    "quota_daily": row["quota_daily"],
                    "quota_used": row["quota_used"],
                    "quota_remaining": rem,
                })
            except Exception as e:
                try: conn.rollback()
                except Exception: pass
                log_event("ERROR", "check_error", tg_id=tg_id, error=str(e))
                self._send(500, {"ok": False, "error": "db_error"})
            finally:
                conn.close()
            return

        if path == "/pending":
            conn = get_db()
            try:
                rows = conn.execute("SELECT tg_id, username, first_name, created_at, auto_approve_at FROM users WHERE status='pending' ORDER BY created_at ASC").fetchall()
                self._send(200, {"ok": True, "pending": [dict(r) for r in rows]})
            finally:
                conn.close()
            return

        if path == "/users":
            st = (qs.get("status") or [""])[0].strip()
            conn = get_db()
            try:
                if st:
                    rows = conn.execute("SELECT tg_id, username, first_name, role, status, quota_daily, quota_used, created_at FROM users WHERE status=? ORDER BY created_at DESC LIMIT 100", (st,)).fetchall()
                else:
                    rows = conn.execute("SELECT tg_id, username, first_name, role, status, quota_daily, quota_used, created_at FROM users ORDER BY created_at DESC LIMIT 100").fetchall()
                self._send(200, {"ok": True, "users": [dict(r) for r in rows]})
            finally:
                conn.close()
            return

        if path == "/stats":
            conn = get_db()
            try:
                counts = {r["status"]: r["c"] for r in conn.execute("SELECT status, COUNT(*) c FROM users GROUP BY status").fetchall()}
                used_today = conn.execute("SELECT COALESCE(SUM(quota_used), 0) s FROM users WHERE last_reset_date=?", (today_utc(),)).fetchone()["s"]
                self._send(200, {
                    "ok": True,
                    "pending": counts.get("pending", 0),
                    "active": counts.get("active", 0),
                    "rejected": counts.get("rejected", 0),
                    "blocked": counts.get("blocked", 0),
                    "quota_used_today": used_today,
                })
            finally:
                conn.close()
            return

        self._send(404, {"ok": False, "error": "not_found"})

    def do_POST(self):
        if not self._authorized():
            self._send(401, {"ok": False, "error": "unauthorized"})
            return

        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        try:
            body = self._read_json()
        except Exception:
            self._send(400, {"ok": False, "error": "invalid_json"})
            return

        if path == "/auto-approve-tick":
            cnt = run_auto_approve_tick()
            self._send(200, {"ok": True, "approved_count": cnt})
            return

        raw_id = body.get("tg_id")
        if raw_id is None or not str(raw_id).lstrip("-").isdigit():
            self._send(400, {"ok": False, "error": "invalid_tg_id"})
            return
        tg_id = int(raw_id)
        now = int(time.time())

        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if path == "/register":
                existing = conn.execute("SELECT status FROM users WHERE tg_id=?", (tg_id,)).fetchone()
                if existing:
                    conn.commit()
                    self._send(200, {"ok": True, "tg_id": tg_id, "status": existing["status"], "existing": True})
                    return
                auto_min = _get_setting_int(conn, "auto_approve_minutes", DEFAULT_AUTO_APPROVE_MIN)
                def_q = _get_setting_int(conn, "default_quota", DEFAULT_QUOTA)
                conn.execute(
                    "INSERT INTO users (tg_id, username, first_name, role, status, quota_daily, quota_used, last_reset_date, created_at, approved_at, auto_approve_at) VALUES (?, ?, ?, 'public', 'pending', ?, 0, ?, ?, 0, ?)",
                    (tg_id, str(body.get("username", ""))[:64], str(body.get("first_name", ""))[:64], def_q, today_utc(), now, (now + auto_min * 60) if auto_min > 0 else 0)
                )
                conn.commit()
                log_event("INFO", "user_registered", tg_id=tg_id, username=str(body.get("username", "")))
                self._send(200, {"ok": True, "tg_id": tg_id, "status": "pending", "auto_approve_at": (now + auto_min * 60) if auto_min > 0 else 0})
                return

            if path == "/consume":
                amount = max(1, int(body.get("amount", 1)))
                row = conn.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,)).fetchone()
                if not row:
                    conn.commit()
                    self._send(404, {"allowed": False, "reason": "not_found"})
                    return
                row = _ensure_daily_reset_in_tx(conn, row)
                if row["status"] != "active":
                    conn.commit()
                    self._send(200, {"allowed": False, "reason": f"status_{row['status']}", "quota_remaining": 0})
                    return
                if row["role"] == "admin":
                    conn.execute("UPDATE users SET quota_used=quota_used+? WHERE tg_id=?", (amount, tg_id))
                    conn.commit()
                    self._send(200, {"allowed": True, "quota_remaining": 999999})
                    return
                if int(row["quota_used"]) + amount > int(row["quota_daily"]):
                    conn.commit()
                    self._send(200, {"allowed": False, "reason": "quota_exhausted", "quota_remaining": max(0, int(row["quota_daily"]) - int(row["quota_used"]))})
                    return
                new_used = int(row["quota_used"]) + amount
                conn.execute("UPDATE users SET quota_used=? WHERE tg_id=?", (new_used, tg_id))
                conn.commit()
                log_event("INFO", "quota_consumed", tg_id=tg_id, amount=amount, used=new_used, daily=row["quota_daily"])
                self._send(200, {"allowed": True, "quota_remaining": max(0, int(row["quota_daily"]) - new_used)})
                return

            if path == "/approve":
                def_q = _get_setting_int(conn, "default_quota", DEFAULT_QUOTA)
                conn.execute(
                    "UPDATE users SET status='active', approved_at=?, quota_daily=CASE WHEN quota_daily<=0 THEN ? ELSE quota_daily END WHERE tg_id=?",
                    (now, def_q, tg_id)
                )
                conn.commit()
                log_event("INFO", "user_approved", tg_id=tg_id)
                self._send(200, {"ok": True, "tg_id": tg_id, "status": "active"})
                return

            if path == "/reject":
                conn.execute("UPDATE users SET status='rejected' WHERE tg_id=?", (tg_id,))
                conn.commit()
                log_event("INFO", "user_rejected", tg_id=tg_id)
                self._send(200, {"ok": True, "tg_id": tg_id, "status": "rejected"})
                return

            if path == "/block":
                conn.execute("UPDATE users SET status='blocked' WHERE tg_id=?", (tg_id,))
                conn.commit()
                log_event("WARN", "user_blocked", tg_id=tg_id)
                self._send(200, {"ok": True, "tg_id": tg_id, "status": "blocked"})
                return

            if path == "/unblock":
                conn.execute("UPDATE users SET status='active' WHERE tg_id=?", (tg_id,))
                conn.commit()
                log_event("INFO", "user_unblocked", tg_id=tg_id)
                self._send(200, {"ok": True, "tg_id": tg_id, "status": "active"})
                return

            if path == "/set-role":
                new_role = str(body.get("role", "")).strip().lower()
                if new_role not in ("public", "vip", "admin"):
                    conn.commit()
                    self._send(400, {"ok": False, "error": "invalid_role"})
                    return
                cur = conn.execute("UPDATE users SET role=? WHERE tg_id=?", (new_role, tg_id))
                conn.commit()
                if cur.rowcount == 0:
                    self._send(404, {"ok": False, "error": "not_found"})
                    return
                log_event("INFO", "role_updated", tg_id=tg_id, role=new_role)
                self._send(200, {"ok": True, "tg_id": tg_id, "role": new_role})
                return

            if path == "/set-quota":
                qd = max(0, int(body.get("quota_daily", DEFAULT_QUOTA)))
                conn.execute("UPDATE users SET quota_daily=? WHERE tg_id=?", (qd, tg_id))
                conn.commit()
                log_event("INFO", "quota_updated", tg_id=tg_id, quota_daily=qd)
                self._send(200, {"ok": True, "tg_id": tg_id, "quota_daily": qd})
                return

            conn.commit()
            self._send(404, {"ok": False, "error": "not_found"})
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            log_event("ERROR", "post_error", path=path, tg_id=tg_id, error=str(e))
            _notify_uac("User Registry Error", f"{path} ({tg_id}): {e}")
            self._send(500, {"ok": False, "error": "internal_error"})
        finally:
            conn.close()

if __name__ == "__main__":
    t = threading.Thread(target=_auto_approve_loop, daemon=True)
    t.start()
    ThreadingHTTPServer(("127.0.77.1", 7040), Handler).serve_forever()
