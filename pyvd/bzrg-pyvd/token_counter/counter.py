#!/usr/bin/env python3
import json, sqlite3
from datetime import datetime, timezone
from pathlib import Path

UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")
LOG_PATH = Path("/srv/bzrg/pyvd/logs/token_counter.jsonl")

try:
    import tiktoken
    _ENC = tiktoken.get_encoding("cl100k_base")
except Exception:
    _ENC = None

def count_text_tokens(text: str) -> int:
    s = str(text or "")
    if not s:
        return 0
    if _ENC is not None:
        try:
            return len(_ENC.encode(s))
        except Exception:
            pass
    return max(1, len(s) // 4)

def _init_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS token_usage (
            id INTEGER PRIMARY KEY,
            ts TEXT NOT NULL,
            agent TEXT NOT NULL,
            brain TEXT NOT NULL,
            conv TEXT,
            input_tokens INTEGER,
            output_tokens INTEGER,
            cost_usd REAL,
            provider TEXT
        )
    """)

def record_usage(agent: str, brain: str, input_text: str = "", output_text: str = "", usage: dict = None, conv: str = "", cost_usd: float = 0.0, provider: str = "9router") -> dict:
    u = usage or {}
    in_tok = int(u.get("prompt_tokens") or u.get("input_tokens") or count_text_tokens(input_text))
    out_tok = int(u.get("completion_tokens") or u.get("output_tokens") or count_text_tokens(output_text))
    ts = datetime.now(timezone.utc).isoformat()

    conn = sqlite3.connect(UAC_DB, timeout=15, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        _init_table(conn)
        conn.execute(
            "INSERT INTO token_usage (ts, agent, brain, conv, input_tokens, output_tokens, cost_usd, provider) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ts, agent, brain, conv, in_tok, out_tok, float(cost_usd), provider)
        )
        conn.commit()
    except Exception:
        try: conn.rollback()
        except Exception: pass
        raise
    finally:
        conn.close()

    rec = {"ts": ts, "agent": agent, "brain": brain, "conv": conv, "input_tokens": in_tok, "output_tokens": out_tok, "provider": provider}
    try:
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return rec
