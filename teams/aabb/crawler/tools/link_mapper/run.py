import re, urllib.parse, urllib.request

def execute(params: dict) -> dict:
    url = str(params.get("url", "")).strip()
    if not url.startswith("http"):
        raise ValueError("آدرس URL معتبر نیست")
    req = urllib.request.Request(url, headers={"User-Agent": "CCIL-Crawlr/1.0"})
    raw = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", errors="ignore")
    base_host = urllib.parse.urlparse(url).netloc
    internal, external = [], []
    seen = set()
    for m in re.findall(r'href=["\']([^"\'#]+)["\']', raw, flags=re.I):
        full = urllib.parse.urljoin(url, m.strip())
        if not full.startswith("http") or full in seen:
            continue
        seen.add(full)
        if urllib.parse.urlparse(full).netloc == base_host:
            internal.append(full)
        else:
            external.append(full)
    return {
        "url": url,
        "internal_count": len(internal),
        "external_count": len(external),
        "internal_sample": internal[:15],
        "external_sample": external[:10],
        "_learned_tip": "تبدیل لینک‌های نسبی با urljoin و تفکیک دامنه داخلی از خارجی نقشه سایت را بدون تکرار استخراج می‌کند."
    }
