import json, urllib.parse, urllib.request

def execute(params: dict) -> dict:
    q = str(params.get("query", "")).strip()
    if not q:
        raise ValueError("عبارت جستجو خالی است")
    limit = min(int(params.get("limit", 5)), 10)
    url = f"https://api.github.com/search/repositories?q={urllib.parse.quote(q)}&sort=stars&per_page={limit}"
    req = urllib.request.Request(url, headers={"User-Agent": "CCIL-Crawlr/1.0", "Accept": "application/vnd.github+json"})
    data = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
    items = [
        {"name": x.get("full_name"), "stars": x.get("stargazers_count", 0), "url": x.get("html_url"), "desc": (x.get("description") or "")[:140]}
        for x in data.get("items", [])
    ]
    return {
        "query": q,
        "count": len(items),
        "items": items,
        "_learned_tip": "محدود کردن خروجی جستجوی گیت‌هاب به ۵ تا ۱۰ نتیجه برتر مصرف توکن پاسخ تلگرام را بهینه نگه می‌دارد."
    }
