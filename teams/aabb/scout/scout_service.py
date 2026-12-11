#!/usr/bin/env python3
import json, os, re, urllib.parse, urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path("/srv/bzrg/teams/aabb/scout")
REPORTS_DIR = BASE_DIR / "reports"
BOT_TOKEN = os.environ.get("CODR1_BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("CODR1_WEBHOOK_SECRET", "")
ADMIN_ID = int(os.environ.get("ADMIN_TELEGRAM_ID", "0") or 0)

def tg_send(chat_id, text, reply_markup=None):
    if not BOT_TOKEN or not chat_id:
        return
    payload = {"chat_id": chat_id, "text": text[:4000], "parse_mode": "HTML"}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=15).read()
    except Exception:
        pass

def search_github_repos(query: str, limit: int = 5):
    q = urllib.parse.quote(query)
    url = f"https://api.github.com/search/repositories?q={q}&sort=stars&order=desc&per_page={limit}"
    req = urllib.request.Request(url, headers={"User-Agent": "CCIL-Scout/1.0", "Accept": "application/vnd.github+json"})
    try:
        data = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
        items = []
        for r in data.get("items", []):
            items.append({
                "name": r.get("full_name"),
                "stars": r.get("stargazers_count", 0),
                "language": r.get("language") or "N/A",
                "description": (r.get("description") or "")[:180],
                "url": r.get("html_url"),
            })
        return items
    except Exception as e:
        return [{"error": str(e)}]

def fetch_and_extract(url: str, max_chars: int = 6000):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; CCIL-Scout/1.0)"})
    try:
        raw = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", errors="ignore")
        title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S)
        title = re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else url
        clean = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.I | re.S)
        clean = re.sub(r"<[^>]+>", " ", clean)
        clean = re.sub(r"\s+", " ", clean).strip()[:max_chars]
        return {"ok": True, "url": url, "title": title, "excerpt": clean}
    except Exception as e:
        return {"ok": False, "url": url, "error": str(e)}

def run_idea_research(identity: dict):
    title = identity.get("title", "Untitled Project")
    keywords = identity.get("keywords") or title
    must_haves = identity.get("must_haves") or []
    gh_results = search_github_repos(keywords, limit=5)

    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "project_title": title,
        "keywords": keywords,
        "must_haves": must_haves,
        "github_matches": gh_results,
    }
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    (REPORTS_DIR / f"research_{ts}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # ارسال گزارش خلاصه به ربات تلگرام Scout برای اطلاع ادمین
    if ADMIN_ID:
        lines = [f"🔍 <b>[Scout · گزارش تحقیق پروژه]</b>", f"📌 <b>پروژه:</b> {title}", f"🔑 <b>کلیدواژه:</b> <code>{keywords}</code>\n"]
        for idx, g in enumerate(gh_results, 1):
            if "error" in g:
                lines.append(f"⚠️ خطای گیت‌هاب: {g['error']}")
            else:
                lines.append(f"{idx}. <a href='{g['url']}'>{g['name']}</a> ⭐ {g['stars']} ({g['language']})\n   <i>{g['description']}</i>")
        tg_send(ADMIN_ID, "\n".join(lines))

    return report

class ScoutHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(200, {"ok": True, "agent": "scout", "role": "Web Crawler, GitHub & Competitive Research"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        path = self.path.rstrip("/")

        # ۱. وب‌هوک تلگرام اختصاصی ربات Scout (/tg0)
        if path == "/tg0":
            if WEBHOOK_SECRET and self.headers.get("X-Telegram-Bot-Api-Secret-Token", "") != WEBHOOK_SECRET:
                self._send(403, {"ok": False})
                return
            msg = body.get("message") or {}
            chat_id = (msg.get("chat") or {}).get("id")
            text = (msg.get("text") or "").strip()
            if chat_id and chat_id == ADMIN_ID and text:
                if text.startswith("http://") or text.startswith("https://"):
                    res = fetch_and_extract(text, max_chars=2500)
                    out = f"🕷️ <b>[Scout Crawl]</b>\n📄 <b>{res.get('title','')}</b>\n\n{res.get('excerpt', res.get('error',''))[:3000]}"
                    tg_send(chat_id, out)
                else:
                    q = text.replace("/search", "").strip()
                    repos = search_github_repos(q, limit=5)
                    lines = [f"🔍 <b>[Scout Search]</b> برای: <code>{q}</code>\n"]
                    for i, r in enumerate(repos, 1):
                        if "error" in r:
                            lines.append(f"⚠️ {r['error']}")
                        else:
                            lines.append(f"{i}. <a href='{r['url']}'>{r['name']}</a> ⭐ {r['stars']} ({r['language']})\n   <i>{r['description']}</i>")
                    tg_send(chat_id, "\n".join(lines))
            self._send(200, {"ok": True})
            return

        # ۲. فراخوانی از سمت codr یا MCP Hub
        if path == "/research":
            rep = run_idea_research(body)
            self._send(200, {"ok": True, "report": rep})
            return

        if path == "/crawl":
            url = body.get("url", "")
            rep = fetch_and_extract(url, max_chars=int(body.get("max_chars", 6000)))
            self._send(200, rep)
            return

        self._send(404, {"ok": False, "error": "Unknown route"})

if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.77.1", 7102), ScoutHandler).serve_forever()
