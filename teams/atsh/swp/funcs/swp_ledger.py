import hashlib, json, sqlite3
from datetime import datetime, timezone
from pathlib import Path

SWP_DB = Path("/srv/bzrg/teams/atsh/history/swp.db")

def _infer_category(p: Path) -> str:
    ext = p.suffix.lower()
    if ext in (".mp3", ".ogg", ".wav", ".m4a", ".flac", ".opus"):
        return "audio"
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"):
        return "image"
    if ext == ".pdf":
        return "pdf"
    if ext in (".csv", ".tsv", ".json", ".jsonl", ".xlsx", ".parquet", ".db", ".sqlite"):
        return "data"
    if ext in (".html", ".htm"):
        return "html"
    if ext in (".py", ".js", ".ts", ".sh", ".go", ".rs", ".sql", ".service", ".timer"):
        return "code"
    if ext in (".md", ".txt", ".docx", ".rtf", ".tex"):
        return "doc"
    return "other"


def _infer_topic_class(p: Path, creator: str = "", source_refs: list = None) -> str:
    rp = str(p).lower()
    ext = p.suffix.lower()
    cr = (creator or "").lower()
    refs_str = " ".join(str(x) for x in (source_refs or [])).lower()

    # 1. kodnevisi
    if ext in (".py", ".js", ".ts", ".sh", ".go", ".rs", ".sql", ".service", ".timer") or "/agents/" in rp or "/services/" in rp or cr in ("codr", "dbugr"):
        return "kodnevisi"
    # 2. amuzeshi
    if any(k in rp or k in refs_str for k in ("baft_synthesize", "feynman_explain", "concept_tree", "teach", "grill")):
        return "amuzeshi"
    # 3. elmi
    if any(k in refs_str or k in rp for k in ("doi:", "10.", "paper_chunk", "paper_podcast", "arxiv", "research")):
        return "elmi"
    # 4. ettelat
    if any(k in rp or k in refs_str for k in ("web_extract", "gh_search", "link_mapper")):
        return "ettelat"
    # 5. ruzmarre
    if any(k in rp or k in refs_str for k in ("/digests/", "/ment/", "self_heal", "battery", "plan", "ops")):
        return "ruzmarre"
    # 6. sayer
    return "sayer"

def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

def get_swp_db():
    SWP_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(SWP_DB, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS file_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        agent TEXT NOT NULL,
        file_path TEXT NOT NULL UNIQUE,
        size_bytes INTEGER NOT NULL,
        file_type TEXT NOT NULL,
        policy TEXT NOT NULL DEFAULT 'keep',
        status TEXT NOT NULL DEFAULT 'registered',
        note TEXT DEFAULT ''
    )""")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS transfer_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        arm TEXT NOT NULL,
        item TEXT NOT NULL,
        ok INTEGER NOT NULL,
        note TEXT DEFAULT ''
    )""")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS file_cards (
        file_id TEXT PRIMARY KEY,
        path TEXT NOT NULL UNIQUE,
        sha256 TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        week_tag TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'doc',
        tags TEXT NOT NULL DEFAULT '[]',
        source_refs TEXT NOT NULL DEFAULT '[]',
        policy TEXT NOT NULL DEFAULT 'keep',
        destination TEXT NOT NULL DEFAULT 'pending',
        dest_url TEXT DEFAULT '',
        dest_msg_id TEXT DEFAULT '',
        decided_by TEXT DEFAULT '',
        decided_at TEXT DEFAULT '',
        current_location TEXT NOT NULL DEFAULT 'local',
        location_history TEXT NOT NULL DEFAULT '[]',
        proposed_category TEXT DEFAULT '',
        auto_classified INTEGER NOT NULL DEFAULT 0
    )""")
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(file_cards)").fetchall()}
    migrations = {
        "current_location": "TEXT NOT NULL DEFAULT 'local'",
        "location_history": "TEXT NOT NULL DEFAULT '[]'",
        "proposed_category": "TEXT DEFAULT ''",
        "auto_classified": "INTEGER NOT NULL DEFAULT 0",
        "topic_class": "TEXT NOT NULL DEFAULT 'sayer'",
    }
    for col, cdef in migrations.items():
        if col not in cols:
            conn.execute(f"ALTER TABLE file_cards ADD COLUMN {col} {cdef}")

    conn.execute("""
    CREATE TABLE IF NOT EXISTS swp_class_corrections (
        pattern TEXT PRIMARY KEY,
        category TEXT NOT NULL,
        hits INTEGER NOT NULL DEFAULT 1,
        last_ts TEXT NOT NULL,
        reason TEXT DEFAULT ''
    )""")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS runtime_kv (
        k TEXT PRIMARY KEY,
        v TEXT NOT NULL
    )""")
    conn.commit()
    return conn

def register_file(agent: str, file_path: str, policy: str = "keep", note: str = "", meta: dict = None) -> dict:
    import time as _t
    for _att in range(4):
        try:
            return _register_file_once(agent, file_path, policy=policy, note=note, meta=meta)
        except sqlite3.OperationalError as _oe:
            if "locked" in str(_oe).lower() and _att < 3:
                _t.sleep(0.4 * (_att + 1))
                continue
            raise

def _register_file_once(agent: str, file_path: str, policy: str = "keep", note: str = "", meta: dict = None) -> dict:
    p = Path(file_path).resolve()
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"فایل یافت نشد: {file_path}"}
    meta = meta or {}
    size_b = p.stat().st_size
    ftype = p.suffix.lower().lstrip(".") or "bin"
    sha = _sha256_file(p)
    base_fid = str(meta.get("file_id") or f"fc_{sha[:12]}")
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    week_tag = str(meta.get("week_tag") or f"{now_dt.isocalendar().year}-W{now_dt.isocalendar().week:02d}")
    category = str(meta.get("category") or _infer_category(p)).strip().lower()
    proposed_cat = str(meta.get("proposed_category") or category).strip().lower()
    topic_cls = str(meta.get("topic_class") or _infer_topic_class(p, agent, meta.get("source_refs"))).strip().lower()
    auto_cls = 1 if meta.get("auto_classified") else 0
    cur_loc = str(meta.get("current_location") or "local").strip()
    loc_hist = json.dumps(meta.get("location_history") or [], ensure_ascii=False)
    tags_json = json.dumps(meta.get("tags") or [], ensure_ascii=False)
    refs_json = json.dumps(meta.get("source_refs") or [], ensure_ascii=False)

    conn = get_swp_db()
    existing_path = conn.execute("SELECT file_id FROM file_cards WHERE path=?", (str(p),)).fetchone()
    was_existing = bool(existing_path)
    if existing_path:
        file_id = existing_path["file_id"]
    else:
        file_id = base_fid
        existing_fid = conn.execute("SELECT path FROM file_cards WHERE file_id=?", (file_id,)).fetchone()
        _salt_i = 0
        while existing_fid and existing_fid["path"] != str(p):
            _salt_i += 1
            file_id = f"fc_{hashlib.sha256((sha + ':' + str(p) + ':' + str(_salt_i)).encode()).hexdigest()[:12]}"
            existing_fid = conn.execute("SELECT path FROM file_cards WHERE file_id=?", (file_id,)).fetchone()

    conn.execute(
        "INSERT INTO file_ledger (ts, agent, file_path, size_bytes, file_type, policy, status, note) "
        "VALUES (?, ?, ?, ?, ?, ?, 'registered', ?) "
        "ON CONFLICT(file_path) DO UPDATE SET ts=excluded.ts, agent=excluded.agent, size_bytes=excluded.size_bytes, "
        "file_type=excluded.file_type, policy=excluded.policy, note=excluded.note",
        (now, agent, str(p), size_b, ftype, policy, note),
    )
    conn.execute(
        "INSERT INTO file_cards (file_id, path, sha256, size_bytes, created_by, created_at, week_tag, category, tags, source_refs, policy, destination, current_location, location_history, proposed_category, auto_classified, topic_class) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?) "
        "ON CONFLICT(file_id) DO UPDATE SET path=excluded.path, sha256=excluded.sha256, size_bytes=excluded.size_bytes, "
        "created_by=excluded.created_by, week_tag=excluded.week_tag, category=excluded.category, "
        "tags=excluded.tags, source_refs=excluded.source_refs, policy=excluded.policy, "
        "proposed_category=excluded.proposed_category, auto_classified=excluded.auto_classified, topic_class=excluded.topic_class "
        "ON CONFLICT(path) DO UPDATE SET sha256=excluded.sha256, size_bytes=excluded.size_bytes, "
        "created_by=excluded.created_by, week_tag=excluded.week_tag, category=excluded.category, "
        "tags=excluded.tags, source_refs=excluded.source_refs, policy=excluded.policy, "
        "proposed_category=excluded.proposed_category, auto_classified=excluded.auto_classified, topic_class=excluded.topic_class",
        (file_id, str(p), sha, size_b, agent, now, week_tag, category, tags_json, refs_json, policy, cur_loc, loc_hist, proposed_cat, auto_cls, topic_cls),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM file_ledger WHERE file_path=?", (str(p),)).fetchone()
    card = conn.execute("SELECT * FROM file_cards WHERE path=?", (str(p),)).fetchone()
    conn.close()
    return {"ok": True, "already_registered": was_existing, "record": dict(row), "card": dict(card)}


def audit_cold_deletions() -> dict:
    conn = get_swp_db()
    rows = conn.execute(
        "SELECT file_id, path, current_location, location_history FROM file_cards WHERE current_location != 'local'"
    ).fetchall()
    conn.close()
    errors = []
    for r in rows:
        cur_loc = r["current_location"] or ""
        try:
            hist = json.loads(r["location_history"] or "[]")
        except Exception:
            hist = []
        has_cold = any(
            isinstance(h, dict) and (
                h.get("to") == cur_loc
                or str(h.get("to", "")).startswith(("drive:", "tg:", "quarantine:", "github:"))
            )
            for h in hist
        )
        if not hist or not has_cold:
            errors.append({
                "severity": "P0",
                "file_id": r["file_id"],
                "path": r["path"],
                "current_location": cur_loc,
                "reason": "missing_cold_copy_in_location_history",
            })
    return {"checked": len(rows), "p0_errors": errors}


def record_location_move(file_id_or_path: str, to_loc: str, actor: str = "system") -> dict:
    conn = get_swp_db()
    row = conn.execute("SELECT * FROM file_cards WHERE file_id=? OR path=?", (file_id_or_path, file_id_or_path)).fetchone()
    if not row:
        try:
            rp = str(Path(file_id_or_path).resolve())
            row = conn.execute("SELECT * FROM file_cards WHERE path=?", (rp,)).fetchone()
        except Exception:
            pass
    if not row:
        conn.close()
        return {"ok": False, "error": "card_not_found"}
    old_loc = row["current_location"] or "local"
    try:
        hist = json.loads(row["location_history"] or "[]")
    except Exception:
        hist = []
    hist.append({
        "ts": datetime.now(timezone.utc).isoformat(),
        "from": old_loc,
        "to": to_loc,
        "actor": actor,
    })
    conn.execute(
        "UPDATE file_cards SET current_location=?, location_history=? WHERE file_id=?",
        (to_loc, json.dumps(hist, ensure_ascii=False), row["file_id"]),
    )
    conn.commit()
    updated = dict(conn.execute("SELECT * FROM file_cards WHERE file_id=?", (row["file_id"],)).fetchone())
    conn.close()
    return {"ok": True, "card": updated}

def record_class_correction(pattern: str, category: str, reason: str = "") -> dict:
    pat = (pattern or "").strip()
    cat = (category or "other").strip().lower()
    if not pat:
        return {"ok": False, "error": "empty_pattern"}
    now = datetime.now(timezone.utc).isoformat()
    conn = get_swp_db()
    conn.execute(
        "INSERT INTO swp_class_corrections (pattern, category, hits, last_ts, reason) VALUES (?, ?, 1, ?, ?) "
        "ON CONFLICT(pattern) DO UPDATE SET category=excluded.category, hits=swp_class_corrections.hits+1, last_ts=excluded.last_ts, "
        "reason=CASE WHEN excluded.reason!='' THEN excluded.reason ELSE swp_class_corrections.reason END",
        (pat, cat, now, (reason or "").strip()),
    )
    conn.commit()
    row = dict(conn.execute("SELECT * FROM swp_class_corrections WHERE pattern=?", (pat,)).fetchone())
    conn.close()
    return {"ok": True, **row, "auto_classified": row["hits"] >= 3}

def get_learned_category(pattern: str) -> dict | None:
    conn = get_swp_db()
    row = conn.execute("SELECT * FROM swp_class_corrections WHERE pattern=? AND hits >= 3", (pattern,)).fetchone()
    conn.close()
    return dict(row) if row else None

def list_ledger(limit: int = 20, agent: str = "") -> list:
    conn = get_swp_db()
    if agent:
        rows = conn.execute("SELECT * FROM file_ledger WHERE agent=? ORDER BY id DESC LIMIT ?", (agent, limit)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM file_ledger ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def query_cards(query: str = "", category: str = "", week_tag: str = "", destination: str = "", location: str = "", topic_class: str = "", limit: int = 20) -> list:
    import re
    conn = get_swp_db()
    sql = "SELECT * FROM file_cards WHERE 1=1"
    args = []
    q_clean = (query or "").strip()
    m_loc = re.search(r"(?:^|\s)loc:(\S+)", q_clean)
    if m_loc:
        if not location:
            location = m_loc.group(1).strip()
        q_clean = (q_clean[:m_loc.start()] + " " + q_clean[m_loc.end():]).strip()
    m_top = re.search(r"(?:^|\s)topic:(\S+)", q_clean)
    if m_top:
        if not topic_class:
            topic_class = m_top.group(1).strip().lower()
        q_clean = (q_clean[:m_top.start()] + " " + q_clean[m_top.end():]).strip()

    if q_clean:
        like = f"%{q_clean}%"
        sql += " AND (path LIKE ? OR category LIKE ? OR tags LIKE ? OR source_refs LIKE ? OR week_tag LIKE ? OR created_by LIKE ? OR current_location LIKE ?)"
        args.extend([like, like, like, like, like, like, like])
    if category:
        sql += " AND category=?"
        args.append(category.strip().lower())
    if week_tag:
        sql += " AND week_tag=?"
        args.append(week_tag.strip())
    if destination:
        sql += " AND destination=?"
        args.append(destination.strip())
    if location:
        sql += " AND current_location LIKE ?"
        args.append(f"{location.strip()}%")
    if topic_class:
        sql += " AND topic_class=?"
        args.append(topic_class.strip().lower())
    sql += " ORDER BY created_at DESC LIMIT ?"
    args.append(int(limit))
    rows = conn.execute(sql, tuple(args)).fetchall()
    conn.close()
    return [dict(r) for r in rows]
