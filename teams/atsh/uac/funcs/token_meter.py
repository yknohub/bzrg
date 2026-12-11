import json, sqlite3
from datetime import datetime, timezone
from pathlib import Path

R9_DB = Path("/root/.9router/db/data.sqlite")
UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")

def log_ccil_tokens(source: str, channel: str, in_tok: int, out_tok: int):
    conn = sqlite3.connect(UAC_DB)
    conn.execute(
        "INSERT INTO ccil_token_ledger (ts, source, channel, prompt_tokens, completion_tokens) VALUES (?, ?, ?, ?, ?)",
        (datetime.now(timezone.utc).isoformat(), source, channel, int(in_tok), int(out_tok))
    )
    conn.commit()
    conn.close()

def get_token_usage_report(start_date: str = "", end_date: str = "") -> str:
    s_filter = start_date.strip() or "2020-01-01"
    e_filter = (end_date.strip() + "T23:59:59") if end_date.strip() else "2099-12-31T23:59:59"

    r9_in = r9_out = r9_reqs = 0
    by_provider = {}
    if R9_DB.exists():
        conn = sqlite3.connect(R9_DB)
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT provider, COALESCE(promptTokens,0), COALESCE(completionTokens,0) FROM usageHistory WHERE timestamp >= ? AND timestamp <= ?",
            (s_filter, e_filter)
        ).fetchall()
        for pr, pt, ct in rows:
            r9_reqs += 1
            r9_in += int(pt or 0)
            r9_out += int(ct or 0)
            p_acc = by_provider.setdefault(str(pr), [0, 0])
            p_acc[0] += int(pt or 0)
            p_acc[1] += int(ct or 0)
        conn.close()

    ccil_in = ccil_out = ccil_reqs = 0
    if UAC_DB.exists():
        conn = sqlite3.connect(UAC_DB)
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT COALESCE(prompt_tokens,0), COALESCE(completion_tokens,0) FROM ccil_token_ledger WHERE ts >= ? AND ts <= ?",
            (s_filter, e_filter)
        ).fetchall()
        for pt, ct in rows:
            ccil_reqs += 1
            ccil_in += int(pt or 0)
            ccil_out += int(ct or 0)
        conn.close()

    tot_all = r9_in + r9_out + ccil_in + ccil_out
    return json.dumps({
        "period": {"from": s_filter, "to": e_filter},
        "total_tokens_all_ccil": tot_all,
        "total_millions": round(tot_all / 1_000_000, 4),
        "nine_router": {"requests": r9_reqs, "input_tokens": r9_in, "output_tokens": r9_out, "by_provider": by_provider},
        "direct_ccil_channels": {"requests": ccil_reqs, "input_tokens": ccil_in, "output_tokens": ccil_out}
    }, ensure_ascii=False)
