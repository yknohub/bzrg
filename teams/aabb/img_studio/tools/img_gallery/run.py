from pathlib import Path

IMG_DIR = Path("/srv/bzrg/teams/aabb/files/img_studio")

def execute(params: dict) -> dict:
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    files = [{"name": f.name, "size_bytes": f.stat().st_size} for f in IMG_DIR.iterdir() if f.is_file()]
    return {
        "directory": str(IMG_DIR),
        "count": len(files),
        "items": files[:20],
        "_learned_tip": "نگهداری تمام خروجی‌های تصویری در storage/muss/img_studio مدیریت انتقال به Drive/Telegram را متمرکز می‌کند."
    }
