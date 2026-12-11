#!/usr/bin/env python3
import argparse, json, sqlite3, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/pyvd")
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from shared.llm_client import chat_completion
from swp_ledger import get_swp_db, register_file

LOGS_DIR = Path("/srv/bzrg/logs")
UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")
DIGESTS_ROOT = Path("/srv/bzrg/teams/aabb/daily/digests")
TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))

def discover_agents() -> list[str]:
    agents = {"codr", "blendr", "crawlr", "feynr", "muss", "nuls", "uac", "secretary"}
    ag_root = Path("/srv/bzrg/agents")
    if ag_root.exists():
        for d in ag_root.iterdir():
            if d.is_dir() and not d.name.startswith("."):
                agents.add(d.name)
    return sorted(agents)

def collect_24h_data(agent: str) -> dict:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    cutoff_iso = cutoff.isoformat()
    log_lines, errors = [], []
    for name in ("secretary.jsonl", "a2a_gateway.jsonl", "llm_client.jsonl", "user_registry.jsonl"):
        lp = LOGS_DIR / name
        if not lp.exists():
            continue
        try:
            for line in lp.read_text(encoding="utf-8", errors="ignore").splitlines()[-800:]:
                if agent.lower() in line.lower():
                    log_lines.append(f"[{name}] {line[:180]}")
                    if '"ERROR"' in line or '"WARN"' in line or "error" in line.lower():
                        errors.append(f"[{name}] {line[:180]}")
        except Exception:
            pass

    notifs = []
    if UAC_DB.exists():
        try:
            uc = sqlite3.connect(UAC_DB)
            uc.row_factory = sqlite3.Row
            rows = uc.execute("SELECT ts, urgency, title, body_text FROM uac_notifications_v2 WHERE source LIKE ? AND ts >= ? ORDER BY id DESC LIMIT 20", (f"%{agent}%", cutoff_iso)).fetchall()
            notifs = [dict(r) for r in rows]
            uc.close()
        except Exception:
            pass

    swp_hits = []
    try:
        sc = get_swp_db()
        rows = sc.execute("SELECT pattern, category, hits, reason FROM swp_class_corrections ORDER BY hits DESC LIMIT 10").fetchall()
        swp_hits = [dict(r) for r in rows]
        sc.close()
    except Exception:
        pass

    return {
        "agent": agent,
        "log_count": len(log_lines),
        "sample_logs": log_lines[-15:],
        "error_count": len(errors),
        "sample_errors": errors[-10:],
        "notifs": notifs,
        "swp_hits": swp_hits,
    }

def build_digest_md(agent: str, data: dict, date_str: str) -> str:
    prompt = (
        f"خلاصه ۲۴ ساعته ایجنت {agent} ({date_str}) را به فارسی با این ۴ تیتر دقیق بساز:\n"
        "## رویدادها\n## خطاها\n## یادگیری‌ها\n## پیشنهادهای ساختاری (کاربر و سیستم)\n\n"
        f"داده خام: {json.dumps(data, ensure_ascii=False)[:3500]}"
    )
    summary = ""
    try:
        res = chat_completion(
            agent="agent_digest",
            messages=[{"role": "user", "content": prompt}],
            models=["gemini-2.5-flash"],
            temperature=0.2,
            timeout=15,
        )
        summary = (res.get("content") or "").strip() if isinstance(res, dict) else ""
    except Exception:
        summary = ""

    if not summary or "## رویدادها" not in summary:
        ev_lines = "\n".join(f"- {l}" for l in data["sample_logs"][:5]) or "- رویداد خاصی در ۲۴ ساعت گذشته ثبت نشد."
        er_lines = "\n".join(f"- {e}" for e in data["sample_errors"][:5]) or "- خطایی ثبت نشد."
        lr_lines = "\n".join(f"- الگوی `{h['pattern']}` → `{h['category']}` (hits={h['hits']})" for h in data["swp_hits"][:5]) or "- الگوی جدیدی ثبت نشد."
        summary = (
            f"# گزارش ۲۴ ساعته ایجنت `{agent}` — {date_str}\n\n"
            f"## رویدادها\nتعداد کل رخدادهای لاگ: **{data['log_count']}** | نوتیفیکیشن‌ها: **{len(data['notifs'])}**\n{ev_lines}\n\n"
            f"## خطاها\nتعداد خطا/هشدار: **{data['error_count']}**\n{er_lines}\n\n"
            f"## یادگیری‌ها\n{lr_lines}\n\n"
            f"## پیشنهادهای ساختاری (کاربر و سیستم)\n- بازبینی الگوهای با خطای تکراری و تنظیم سقف منابع در صورت افزایش حجم لاگ.\n"
        )
    return summary

def generate_for_agent(agent: str, date_str: str = "") -> dict:
    if not date_str:
        date_str = datetime.now(TEHRAN_TZ).strftime("%Y-%m-%d")
    data = collect_24h_data(agent)
    md = build_digest_md(agent, data, date_str)
    out_dir = DIGESTS_ROOT / agent
    out_dir.mkdir(parents=True, exist_ok=True)
    out_p = out_dir / f"{date_str}.md"
    out_p.write_text(md, encoding="utf-8")
    reg = register_file("agent_digest", str(out_p), policy="keep", note=f"گزارش ۲۴ ساعته {agent}", meta={"category": "digest", "tags": ["digest", agent, date_str]})
    return {"ok": True, "agent": agent, "path": str(out_p), "file_id": (reg.get("card") or {}).get("file_id")}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", default="")
    args = ap.parse_args()
    if args.agent:
        print(json.dumps(generate_for_agent(args.agent), ensure_ascii=False, indent=2))
    else:
        res = [generate_for_agent(a) for a in discover_agents()]
        print(json.dumps({"ok": True, "count": len(res), "digests": res}, ensure_ascii=False))
