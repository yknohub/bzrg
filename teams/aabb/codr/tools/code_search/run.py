from pathlib import Path

ALLOWED_ROOT = Path("/srv/bzrg").resolve()

def execute(params: dict) -> dict:
    raw_p = str(params.get("path", "/srv/bzrg/agents")).strip()
    root = Path(raw_p).resolve()
    if ALLOWED_ROOT not in (root, *root.parents):
        raise PermissionError(f"دسترسی خارج از محدوده مجاز /srv/bzrg مسدود شد: {raw_p}")
    q = str(params.get("query", "")).strip()
    hits = []
    if q and root.exists():
        for f in root.rglob("*.py"):
            if "__pycache__" in f.parts:
                continue
            txt = f.read_text(encoding="utf-8", errors="ignore")
            if q in txt:
                hits.append(str(f))
    return {"query": q, "matches": hits[:20], "_learned_tip": "فیلتر روی پسوند .py و قفل مسیر روی /srv/bzrg سرعت و امنیت جستجو را تضمین می‌کند."}
