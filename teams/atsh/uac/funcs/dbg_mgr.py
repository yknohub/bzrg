import json, os, subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .battery_tehran import TEHRAN_TZ
from .db import get_db
from .jit_notify import send_jit_card
from .tg_client import ADMIN_ID, tg_call

STATE_FILE = Path("/srv/bzrg/teams/atsh/uac/compiled/dbg_state.json")
HIST_FILE = Path("/srv/bzrg/teams/atsh/uac/compiled/dbg_history.jsonl")

DEFAULT_STATE = {
    "mode": "dbugr",
    "project_scope": "/srv/bzrg/teams/aabb/spokesperson",
    "protected_paths": [
        "/srv/bzrg/teams/atsh/uac",
        "/srv/bzrg/teams/atsh/swp",
        "/srv/bzrg/pyvd/registry"
    ]
}

def load_dbg_state() -> dict:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    if STATE_FILE.exists():
        try:
            d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            for k, v in DEFAULT_STATE.items():
                d.setdefault(k, v)
            return d
        except Exception:
            pass
    save_dbg_state(DEFAULT_STATE)
    return dict(DEFAULT_STATE)

def save_dbg_state(st: dict):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")

def set_dbg_mode(mode: str) -> dict:
    st = load_dbg_state()
    st["mode"] = "dbugr(root)" if mode in ("root", "dbugr(root)") else "dbugr"
    save_dbg_state(st)
    log_dbg_event("mode_change", st["mode"], f"تغییر حالت دیباگر به {st['mode']}")
    return st

def set_project_scope(path_str: str) -> dict:
    st = load_dbg_state()
    st["project_scope"] = str(Path(path_str.strip()).resolve())
    save_dbg_state(st)
    log_dbg_event("scope_change", st["project_scope"], "تغییر پوشه پروژه فعال")
    return st

def add_protected_path(path_str: str) -> dict:
    st = load_dbg_state()
    p = str(Path(path_str.strip()).resolve())
    if p not in st["protected_paths"]:
        st["protected_paths"].append(p)
        save_dbg_state(st)
    log_dbg_event("protect_add", p, "افزودن مسیر حساس")
    return st

def log_dbg_event(kind: str, target: str, summary: str):
    HIST_FILE.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "ts_ir": datetime.now(TEHRAN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "kind": kind,
        "target": target,
        "summary": summary[:400],
    }
    with HIST_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")

def check_protected_access(target_path: Path, op: str = "read") -> tuple[bool, str]:
    st = load_dbg_state()
    t_str = str(target_path.resolve())
    matched_prot = next((p for p in st.get("protected_paths", []) if t_str == p or t_str.startswith(p.rstrip("/") + "/")), None)
    if not matched_prot:
        return True, "ok"

    conn = get_db()
    # بررسی اینکه آیا قبلاً مجوز دائمی یا یک‌بارمصرف برای این مسیر حساس داده شده است
    if conn.execute("SELECT 1 FROM learned_patterns WHERE agent='codr' AND perm='protected' AND pattern=?", (matched_prot,)).fetchone():
        conn.close()
        return True, "learned"

    jit = conn.execute("SELECT id FROM gate_logs WHERE actor='codr' AND perm='protected' AND target=? AND decision='JIT_GRANTED' ORDER BY id DESC LIMIT 1", (matched_prot,)).fetchone()
    if jit:
        conn.execute("UPDATE gate_logs SET decision='JIT_USED' WHERE id=?", (jit["id"],))
        conn.commit(); conn.close()
        tg_call("sendMessage", {"chat_id": ADMIN_ID, "text": f"👁️ <b>[اطلاع‌رسانی UAC]</b> دیباگر وارد مسیر حساس <code>{matched_prot}</code> شد (فایل: <code>{target_path.name}</code>).", "parse_mode": "HTML"})
        return True, "jit_once"

    # ثبت درخواست جدید و ارسال کارت تایید به تلگرام ادمین
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    recent_ask = conn.execute("SELECT reason FROM gate_logs WHERE actor='codr' AND perm='protected' AND target=? AND decision='ASK' AND ts >= ? ORDER BY id DESC LIMIT 1", (matched_prot, cutoff)).fetchone()
    if not recent_ask:
        req_id = f"jit_{int(datetime.now(timezone.utc).timestamp()*1000)}"
        conn.execute("INSERT INTO gate_logs (ts, actor, channel, perm, target, decision, reason) VALUES (?, 'codr', 'dbugr(root)', 'protected', ?, 'ASK', ?)", (datetime.now(timezone.utc).isoformat(), matched_prot, req_id))
        conn.commit()
        send_jit_card(2, "codr", "protected", matched_prot, req_id)
    conn.close()
    return False, f"مسیر حساس '{matched_prot}' نیازمند تایید در UAC است (درخواست به تلگرام ارسال شد)."

def get_recent_changes_and_history(limit: int = 15) -> dict:
    st = load_dbg_state()
    hist = []
    if HIST_FILE.exists():
        for l in HIST_FILE.read_text(encoding="utf-8", errors="ignore").splitlines()[-limit:]:
            try: hist.append(json.loads(l))
            except Exception: pass

    conn = get_db()
    gates = [dict(r) for r in conn.execute("SELECT id, ts, actor, perm, target, decision, reason FROM gate_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
    conn.close()

    # پیدا کردن فایل‌های تغییر یافته در ۶۰ دقیقه اخیر داخل محدوده مجاز
    scan_root = Path(st["project_scope"]) if st["mode"] in ("dbg", "dbugr") else Path("/srv/bzrg")
    recent_files = []
    if scan_root.exists():
        res = subprocess.run(
            ["find", str(scan_root), "-maxdepth", "4", "-type", "f", "-mmin", "-120", "-not", "-path", "*/.*"],
            capture_output=True, text=True
        )
        for line in res.stdout.splitlines()[:25]:
            if any(x in line for x in ("mcp-hub", "vault", "__pycache__", "battery_")):
                continue
            recent_files.append(line)

    return {
        "dbg_mode": st["mode"],
        "project_scope": st["project_scope"],
        "protected_paths": st["protected_paths"],
        "recent_debug_history": hist,
        "recent_uac_gates": gates,
        "recently_modified_files": recent_files,
    }
