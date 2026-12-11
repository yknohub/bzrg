import html, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import register_file

OUT_DIR = Path("/srv/bzrg/teams/aabb/files/file_ops")

def execute(params: dict) -> dict:
    src = str(params.get("path") or params.get("text") or params.get("content") or params.get("query") or "").strip()
    policy = str(params.get("policy", "keep")).strip()
    if not src:
        raise ValueError("مسیر فایل یا متن ورودی خالی است.")
    p = Path(src)
    if p.exists() and p.is_file():
        title = p.stem
        body_txt = p.read_text(encoding="utf-8", errors="ignore")
    else:
        title = str(params.get("title", "document")).strip()
        body_txt = src

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_file = OUT_DIR / f"{title}_{ts_tag}.html"
    doc_html = (
        f"<!doctype html><html lang='fa' dir='rtl'><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title>"
        f"<style>body{{font-family:Tahoma,sans-serif;max-width:820px;margin:40px auto;line-height:1.8;padding:0 16px;background:#fafafa;color:#222}}"
        f"pre{{white-space:pre-wrap;background:#fff;padding:20px;border-radius:10px;border:1px solid #e5e7eb}}</style></head>"
        f"<body><h2>{html.escape(title)}</h2><pre>{html.escape(body_txt)}</pre></body></html>"
    )
    out_file.write_text(doc_html, encoding="utf-8")
    swp = register_file("muss/file_ops", str(out_file), policy=policy, note=f"HTML Pack: {title}")
    return {
        "ok": True,
        "saved_to": str(out_file),
        "size_bytes": out_file.stat().st_size,
        "swp_registered": swp.get("ok", False),
        "_learned_tip": "تبدیل گزارش‌های مارک‌داون به HTML خودکفا نمایش بدون بهم‌ریختگی فارسی را روی موبایل تضمین می‌کند."
    }
