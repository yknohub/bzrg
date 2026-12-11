import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, "/opt/nlm-env/lib/python3.12/site-packages")
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from PIL import Image
from swp_ledger import register_file

OUT_DIR = Path("/srv/bzrg/teams/aabb/files/img_studio")

def execute(params: dict) -> dict:
    src_str = str(params.get("path") or params.get("query") or "").strip()
    fmt = str(params.get("format", "webp")).strip().lower().lstrip(".")
    quality = int(params.get("quality", 85))
    policy = str(params.get("policy", "keep")).strip()
    src = Path(src_str)
    if not src.exists() or not src.is_file():
        raise FileNotFoundError(f"فایل تصویر یافت نشد: {src_str}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_file = OUT_DIR / f"{src.stem}_{ts_tag}.{fmt}"
    with Image.open(src) as img:
        if fmt in ("jpg", "jpeg") and img.mode in ("RGBA", "P"):
            img = img.convert("RGB")
        img.save(out_file, quality=quality, optimize=True)

    swp = register_file("muss/img_studio", str(out_file), policy=policy, note=f"Converted to {fmt}")
    return {
        "ok": True,
        "saved_to": str(out_file),
        "size_bytes": out_file.stat().st_size,
        "swp_registered": swp.get("ok", False),
        "_learned_tip": "تبدیل تصاویر به WebP با کیفیت ۸۵ حجم فایل را تا ۷۰٪ بدون افت کیفیت محسوس کاهش می‌دهد."
    }
