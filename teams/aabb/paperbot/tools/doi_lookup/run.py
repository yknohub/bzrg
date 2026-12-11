#!/usr/bin/env python3
import json, re, urllib.request

def execute(params: dict) -> dict:
    doi = str(params.get("doi") or params.get("query") or "").strip()
    if not re.match(r'^10\.\d{4,9}/[-._;()/:A-Za-z0-9]+$', doi):
        return {"ok": False, "error": "فرمت DOI نامعتبر است"}

    result = {"doi": doi, "sources": []}
    try:
        req = urllib.request.Request(f"https://api.crossref.org/works/{doi}", headers={"User-Agent": "CCIL-PaperBot/1.0 (mailto:ccil@ykno.ir)"})
        with urllib.request.urlopen(req, timeout=15) as r:
            msg = json.loads(r.read().decode("utf-8")).get("message", {})
            titles = msg.get("title") or [""]
            result["title"] = titles[0] if titles else ""
            result["authors"] = [f"{a.get('given', '')} {a.get('family', '')}".strip() for a in msg.get("author", [])]
            ct = msg.get("container-title") or [""]
            result["journal"] = ct[0] if ct else ""
            dp = (msg.get("published-print") or msg.get("published-online") or {}).get("date-parts", [[None]])
            result["year"] = dp[0][0] if dp and dp[0] else None
            result["url"] = msg.get("URL", "")
            result["sources"].append("crossref")
    except Exception as e:
        result["crossref_error"] = str(e)

    try:
        ss_url = f"https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}?fields=title,authors,year,abstract,venue,openAccessPdf,url"
        req = urllib.request.Request(ss_url, headers={"User-Agent": "CCIL-PaperBot/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
            if data.get("abstract"):
                result["abstract"] = data["abstract"]
            if data.get("venue"):
                result["venue"] = data["venue"]
            if (data.get("openAccessPdf") or {}).get("url"):
                result["oa_pdf_url"] = data["openAccessPdf"]["url"]
            result["sources"].append("semantic_scholar")
    except Exception as e:
        result["semantic_scholar_error"] = str(e)

    if not result.get("title") and not result.get("abstract"):
        return {"ok": False, "error": "مقاله با این DOI یافت نشد", "detail": result}
    result["ok"] = True
    result["_learned_tip"] = "استفاده همزمان از CrossRef و Semantic Scholar پوشش متادیتا و لینک OA را به حداکثر می‌رساند."
    return result
