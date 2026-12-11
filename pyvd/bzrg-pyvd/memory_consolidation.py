#!/usr/bin/env python3
import json, sqlite3
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path

UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")
LOG_PATH = Path("/srv/bzrg/pyvd/logs/memory_consolidation.jsonl")
MAX_EPISODES_PER_USER = 150


def _log(level: str, event: str, **fields):
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.now(timezone.utc).isoformat(), "level": level, "event": event, **fields}
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def ensure_memory_tables(conn: sqlite3.Connection):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_episodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            session_id TEXT DEFAULT '',
            ts TEXT NOT NULL,
            topic TEXT DEFAULT 'general',
            key_decisions TEXT DEFAULT '',
            tools_used TEXT DEFAULT '',
            outcome TEXT DEFAULT 'success',
            importance REAL DEFAULT 0.5
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_user_episodes_uid_ts ON user_episodes(user_id, ts)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_profiles (
            user_id TEXT PRIMARY KEY,
            thinking_style TEXT DEFAULT 'تحلیلی',
            preferred_tools TEXT DEFAULT '[]',
            common_topics TEXT DEFAULT '[]',
            expertise_level TEXT DEFAULT 'متوسط',
            last_updated TEXT NOT NULL
        )
    """)


def consolidate_memory() -> dict:
    if not UAC_DB.exists():
        return {"ok": False, "error": "uac_db_missing"}
    conn = sqlite3.connect(UAC_DB, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    ensure_memory_tables(conn)

    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    cutoff_30d = (now - timedelta(days=30)).isoformat()

    merged_count = 0
    pruned_count = 0
    decayed_count = 0
    capped_count = 0
    profiles_updated = 0

    try:
        user_ids = [r[0] for r in conn.execute("SELECT DISTINCT user_id FROM user_episodes LIMIT 500").fetchall()]
        for uid in user_ids:
            conn.execute("BEGIN IMMEDIATE")
            try:
                # 1. Decay episodes older than 30 days
                cur_d = conn.execute(
                    "UPDATE user_episodes SET importance = ROUND(importance * 0.8, 3) WHERE user_id=? AND ts < ?",
                    (uid, cutoff_30d),
                )
                decayed_count += cur_d.rowcount or 0

                # 2. Prune low-importance old episodes
                cur_p = conn.execute(
                    "DELETE FROM user_episodes WHERE user_id=? AND importance < 0.3 AND ts < ?",
                    (uid, cutoff_30d),
                )
                pruned_count += cur_p.rowcount or 0

                # 3. Merge duplicate episodes with same (user_id, topic, day)
                rows = conn.execute(
                    "SELECT id, ts, topic, key_decisions, tools_used, importance FROM user_episodes WHERE user_id=? ORDER BY topic, ts ASC LIMIT 500",
                    (uid,),
                ).fetchall()
                buckets: dict[tuple[str, str], list] = {}
                for r in rows:
                    buckets.setdefault((str(r["topic"]), str(r["ts"])[:10]), []).append(r)

                for (topic, day), grp in buckets.items():
                    if len(grp) <= 1:
                        continue
                    keep = grp[0]
                    tools_set, decs, del_ids = [], [], []
                    max_imp = 0.0
                    for idx, item in enumerate(grp):
                        max_imp = max(max_imp, float(item["importance"] or 0.5))
                        for t in str(item["tools_used"] or "").split(","):
                            t = t.strip()
                            if t and t not in tools_set:
                                tools_set.append(t)
                        d = str(item["key_decisions"] or "").strip()
                        if d and d not in decs:
                            decs.append(d)
                        if idx > 0:
                            del_ids.append(item["id"])
                    merged_imp = min(1.0, max_imp + 0.05 * len(del_ids))
                    conn.execute(
                        "UPDATE user_episodes SET tools_used=?, key_decisions=?, importance=? WHERE id=?",
                        (",".join(tools_set), " | ".join(decs)[:400], merged_imp, keep["id"]),
                    )
                    conn.executemany("DELETE FROM user_episodes WHERE id=?", [(did,) for did in del_ids])
                    merged_count += len(del_ids)

                # 4. Enforce hard cap of 150 episodes per user_id
                cnt_row = conn.execute("SELECT COUNT(*) FROM user_episodes WHERE user_id=?", (uid,)).fetchone()
                total_u = cnt_row[0] if cnt_row else 0
                if total_u > MAX_EPISODES_PER_USER:
                    excess = total_u - MAX_EPISODES_PER_USER
                    cur_c = conn.execute(
                        "DELETE FROM user_episodes WHERE id IN (SELECT id FROM user_episodes WHERE user_id=? ORDER BY importance ASC, ts ASC LIMIT ?)",
                        (uid, excess),
                    )
                    capped_count += cur_c.rowcount or 0

                # 5. Update user_profile
                eps = conn.execute(
                    "SELECT topic, tools_used, importance FROM user_episodes WHERE user_id=? ORDER BY ts DESC LIMIT 100",
                    (uid,),
                ).fetchall()
                if eps:
                    topic_cnt, tool_cnt, imps = Counter(), Counter(), []
                    for e in eps:
                        if e["topic"]:
                            topic_cnt[e["topic"]] += 1
                        for t in str(e["tools_used"] or "").split(","):
                            t = t.strip()
                            if t:
                                tool_cnt[t] += 1
                        imps.append(float(e["importance"] or 0.5))
                    common_topics = [k for k, _ in topic_cnt.most_common(5)]
                    preferred_tools = [k for k, _ in tool_cnt.most_common(5)]
                    avg_imp = sum(imps) / len(imps)
                    thinking_style = "تحلیلی و عمیق" if any(t in ("paper_analysis", "code_debug") for t in common_topics[:2]) else "سریع و عملیاتی"
                    expertise_level = "پیشرفته" if (avg_imp >= 0.65 or len(eps) >= 5) else ("متوسط" if avg_imp >= 0.45 else "مبتدی")
                    conn.execute(
                        """
                        INSERT INTO user_profiles (user_id, thinking_style, preferred_tools, common_topics, expertise_level, last_updated)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(user_id) DO UPDATE SET
                            thinking_style=excluded.thinking_style,
                            preferred_tools=excluded.preferred_tools,
                            common_topics=excluded.common_topics,
                            expertise_level=excluded.expertise_level,
                            last_updated=excluded.last_updated
                        """,
                        (uid, thinking_style, json.dumps(preferred_tools, ensure_ascii=False), json.dumps(common_topics, ensure_ascii=False), expertise_level, now_iso),
                    )
                    profiles_updated += 1
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    except Exception as e:
        conn.close()
        _log("ERROR", "consolidation_failed", error=str(e))
        return {"ok": False, "error": str(e)}

    conn.close()
    summary = {
        "ok": True,
        "merged_episodes": merged_count,
        "decayed_episodes": decayed_count,
        "pruned_episodes": pruned_count,
        "capped_episodes": capped_count,
        "profiles_updated": profiles_updated,
        "ran_at": now_iso,
    }
    _log("INFO", "consolidation_completed", **summary)
    return summary


if __name__ == "__main__":
    print(json.dumps(consolidate_memory(), ensure_ascii=False))

def boost_from_agent_digests() -> int:
    dig_root = Path("/srv/bzrg/teams/aabb/daily/digests")
    if not dig_root.exists():
        return 0
    boosted = 0
    for md in sorted(dig_root.rglob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
        if "## یادگیری‌ها" in md.read_text(encoding="utf-8", errors="ignore"):
            boosted += 1
    _log("INFO", "digest_importance_boost", boosted_digests=boosted)
    return boosted
