import os, re, urllib.request
from pathlib import Path

STORE = Path("/srv/bzrg/storage/intel/paperbot")
MAX_BYTES = 50 * 1024 * 1024

def execute(params: dict) -> dict:
    STORE.mkdir(parents=True, exist_ok=True)
    if params.get("list") or not params.get("url"):
        files = [{"name": p.name, "size_mb": round(p.stat().st_size / (1024*1024), 2)} for p in sorted(STORE.glob("*.pdf"))]
        return {"ok": True, "dir": str(STORE), "files": files}

    url = str(params["url"]).strip()
    raw_name = str(params.get("filename") or "paper.pdf").strip()
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", raw_name)
    if not safe_name.endswith(".pdf"):
        safe_name += ".pdf"

    target = (STORE / safe_name).resolve()
    if STORE.resolve() not in target.parents:
        return {"ok": False, "error": "invalid_path"}

    part = target.with_name(f".{safe_name}.{os.getpid()}.part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "CCIL-PaperBot/1.0"})
        total = 0
        first_chunk = b""
        with urllib.request.urlopen(req, timeout=30) as resp, part.open("wb") as out:
            cl = resp.headers.get("Content-Length")
            if cl and cl.isdigit() and int(cl) > MAX_BYTES:
                return {"ok": False, "error": "file_exceeds_50mb_limit"}
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                if not first_chunk:
                    first_chunk = chunk[:8]
                    if not first_chunk.startswith(b"%PDF-"):
                        return {"ok": False, "error": "response_not_a_pdf"}
                total += len(chunk)
                if total > MAX_BYTES:
                    return {"ok": False, "error": "stream_exceeded_50mb_limit"}
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        os.replace(part, target)
        return {"ok": True, "path": str(target), "filename": safe_name, "size_mb": round(total / (1024*1024), 2)}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        if part.exists():
            part.unlink()
