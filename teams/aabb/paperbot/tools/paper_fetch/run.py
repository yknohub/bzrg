#!/usr/bin/env python3
import hashlib, json, os, re, sys, urllib.parse, urllib.request
from pathlib import Path

STORAGE_DIR = Path("/srv/bzrg/storage/intel/paperbot")

def check_uac_gate(doi: str) -> dict:
    try:
        payload = json.dumps({"agent": "paperbot", "target": f"web:download:{doi}"}).encode("utf-8")
        req = urllib.request.Request("http://127.0.77.1:7010/uac/gate", data=payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return {"allowed": False, "message": f"UAC Gate unreachable: {e}"}

def _stream_pdf(url: str, dest: Path, max_bytes: int, depth: int = 0) -> tuple[bool, str, int]:
    part = dest.with_suffix(".pdf.part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; CCIL-PaperBot/1.0)"})
        with urllib.request.urlopen(req, timeout=45) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            first = r.read(8192)
            if not first:
                return False, "empty_body", 0
            # اگر صفحه HTML بود (مثل Sci-Hub)، تلاش برای استخراج لینک PDF از iframe/embed
            if b"%PDF-" not in first[:1024] and ("html" in ctype or first.lstrip().startswith(b"<")):
                html_txt = (first + r.read(131072)).decode("utf-8", errors="ignore")
                m = re.search(r'(?:iframe|embed)[^>]+src=["\']([^"\']+\.pdf[^"\']*)', html_txt, re.I)
                if m:
                    if depth >= 2:
                        return False, "iframe_depth_exceeded", 0
                    sub_u = urllib.parse.urljoin(url, m.group(1).split("#")[0])
                    return _stream_pdf(sub_u, dest, max_bytes, depth=depth + 1)
                return False, f"not_pdf ({ctype})", 0
            total = len(first)
            if total > max_bytes:
                return False, "exceeds_max_size", total
            with part.open("wb") as f:
                f.write(first)
                while True:
                    chunk = r.read(8192)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        part.unlink(missing_ok=True)
                        return False, "exceeds_max_size", total
                    f.write(chunk)
                f.flush()
                os.fsync(f.fileno())
        os.replace(part, dest)
        return True, "ok", total
    except Exception as e:
        part.unlink(missing_ok=True)
        return False, str(e), 0

def execute(params: dict) -> dict:
    doi = str(params.get("doi") or params.get("query") or "").strip()
    title = str(params.get("title") or "").strip()
    max_size_mb = float(params.get("max_size_mb", 50))
    if not doi and not title:
        return {"ok": False, "error": "doi یا title الزامی است"}

    gate = check_uac_gate(doi or title)
    if not gate.get("allowed"):
        return {"ok": False, "error": gate.get("message", "دانلود توسط UAC مسدود شد")}

    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    key_str = doi or title
    file_hash = hashlib.sha256(key_str.encode()).hexdigest()[:16]
    pdf_path = STORAGE_DIR / f"{file_hash}.pdf"

    if pdf_path.exists() and pdf_path.stat().st_size > 1024:
        size_mb = pdf_path.stat().st_size / (1024 * 1024)
        return {"ok": True, "pdf_path": str(pdf_path), "size_mb": round(size_mb, 2), "source": "cache"}

    candidates = []
    if doi:
        try:
            req = urllib.request.Request(f"https://api.unpaywall.org/v2/{doi}?email=ccil@ykno.ir", headers={"User-Agent": "CCIL-PaperBot/1.0"})
            with urllib.request.urlopen(req, timeout=12) as r:
                d = json.loads(r.read().decode("utf-8"))
                u = (d.get("best_oa_location") or {}).get("url_for_pdf")
                if u:
                    candidates.append(("unpaywall", u))
        except Exception:
            pass
        try:
            req = urllib.request.Request(f"https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}?fields=openAccessPdf,title", headers={"User-Agent": "CCIL-PaperBot/1.0"})
            with urllib.request.urlopen(req, timeout=12) as r:
                d = json.loads(r.read().decode("utf-8"))
                u = (d.get("openAccessPdf") or {}).get("url")
                if u:
                    candidates.append(("semantic_scholar", u))
                if not title and d.get("title"):
                    title = d["title"]
        except Exception:
            pass

    if title:
        try:
            q = urllib.parse.quote(title[:100])
            req = urllib.request.Request(f"http://export.arxiv.org/api/query?search_query=all:{q}&max_results=1", headers={"User-Agent": "CCIL-PaperBot/1.0"})
            with urllib.request.urlopen(req, timeout=12) as r:
                xml_data = r.read().decode("utf-8", errors="ignore")
                m = re.search(r'<id>(https?://arxiv\.org/abs/[^<]+)</id>', xml_data)
                if m:
                    aid = m.group(1).split("/")[-1]
                    candidates.append(("arxiv", f"https://arxiv.org/pdf/{aid}.pdf"))
        except Exception:
            pass


    max_bytes = int(max_size_mb * 1024 * 1024)
    errors = []
    for src_name, url in candidates:
        ok, err, total = _stream_pdf(url, pdf_path, max_bytes)
        if ok:
            try:
                if "/srv/bzrg/teams/atsh/swp" not in sys.path:
                    sys.path.insert(0, "/srv/bzrg/teams/atsh/swp")
                from funcs.swp_ledger import register_file
                register_file("intel/paperbot", str(pdf_path), policy="tg_offload", note=f"DOI: {doi}")
            except Exception:
                pass
            return {
                "ok": True,
                "pdf_path": str(pdf_path),
                "size_mb": round(total / (1024 * 1024), 2),
                "source": src_name,
                "_learned_tip": f"دانلود از {src_name} با بررسی هدر %PDF- و فایل موقت .part انجام شد.",
            }
        errors.append(f"{src_name}: {err}")

    return {"ok": False, "error": "PDF معتبر یافت نشد", "attempts": errors[:5]}
