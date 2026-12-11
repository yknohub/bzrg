import sys
from pathlib import Path
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import register_file

def execute(params: dict) -> dict:
    p = Path(str(params.get("path", "")).strip())
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"فایل یافت نشد: {p}")
    swp = register_file("muss/file_ops", str(p), policy=str(params.get("policy", "keep")), note="inspected")
    return {
        "path": str(p.resolve()),
        "size_bytes": p.stat().st_size,
        "ext": p.suffix,
        "swp_registered": swp.get("ok", False),
        "_learned_tip": "ثبت مجدد فایل هنگام بازرسی باعث به‌روزرسانی حجم و وضعیت در دفتر کل SWP می‌شود."
    }
