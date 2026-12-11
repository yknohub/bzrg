import hashlib, re, sys, urllib.request
from pathlib import Path
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import register_file

OUT_DIR = Path("/srv/bzrg/storage/intel/crawler")

def execute(params: dict) -> dict:
    raw_u = str(params.get("url") or params.get("text") or "").strip()
    m_u = re.search(r"https?://[^\s\}\]\)\"'<>]+", raw_u)
    url = m_u.group(0) if m_u else raw_u
    if not url.startswith("http"):
        raise ValueError("آدرس URL معتبر نیست")
    req = urllib.request.Request(url, headers={"User-Agent": "CCIL-Crawlr/1.0"})
    raw = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", errors="ignore")
    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S)
    title = re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else "article"
    clean = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.I | re.S)
    clean = re.sub(r"<[^>]+>", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    slug = hashlib.sha1(url.encode()).hexdigest()[:10]
    fpath = OUT_DIR / f"web_{slug}.md"
    fpath.write_text(f"# {title}\nSource: {url}\n\n{clean}\n", encoding="utf-8")
    swp_info = register_file("intel/crawler", str(fpath), policy="keep", note=f"URL: {url[:80]}")

    return {
        "url": url,
        "title": title[:200],
        "saved_to": str(fpath),
        "swp_registered": swp_info.get("ok", False),
        "text": clean[:3000],
        "_learned_tip": "ذخیره خروجی مقاله در storage/intel/crawler و ثبت آنی در swp_ledger ردگیری حجم و منبع را خودکار می‌کند."
    }
