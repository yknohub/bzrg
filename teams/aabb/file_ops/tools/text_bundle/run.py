import hashlib, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import register_file

OUT_DIR = Path("/srv/bzrg/teams/aabb/files/file_ops")

def execute(params: dict) -> dict:
    title = str(params.get("title", "bundle")).strip() or "bundle"
    content = str(params.get("content") or params.get("query") or params.get("goal") or "").strip()
    policy = str(params.get("policy", "keep")).strip()
    if not content:
        raise ValueError("محتوای متنی برای ساخت فایل خالی است")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    h = hashlib.sha1(content.encode("utf-8")).hexdigest()[:6]
    fpath = OUT_DIR / f"{ts_tag}_{h}.md"
    fpath.write_text(f"# {title}\n\n{content}\n", encoding="utf-8")
    swp = register_file("muss/file_ops", str(fpath), policy=policy, note=f"Title: {title[:60]}")
    return {
        "saved_to": str(fpath),
        "size_bytes": fpath.stat().st_size,
        "swp_registered": swp.get("ok", False),
        "_learned_tip": "نام‌گذاری فایل با برچسب زمانی UTC و هش کوتاه مانع بازنویسی فایل‌های قبلی می‌شود."
    }
