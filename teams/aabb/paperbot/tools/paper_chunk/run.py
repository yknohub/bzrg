#!/usr/bin/env python3
import json, os, re
from pathlib import Path

try:
    import fitz
except ImportError:
    fitz = None

def execute(params: dict) -> dict:
    if not fitz:
        return {"ok": False, "error": "PyMuPDF نصب نیست"}
    pdf_path = Path(str(params.get("pdf_path") or params.get("path") or ""))
    if not pdf_path.exists():
        return {"ok": False, "error": f"فایل یافت نشد: {pdf_path}"}

    try:
        doc = fitz.open(str(pdf_path))
        full_text = "\n".join(page.get_text() for page in doc)
        doc.close()
    except Exception as e:
        return {"ok": False, "error": f"خطا در خواندن PDF: {str(e)}"}

    section_patterns = [
        (r'(?im)^\s*(?:\d+\.?\s*)?abstract\b', 'Abstract'),
        (r'(?im)^\s*(?:\d+\.?\s*)?introduction\b', 'Introduction'),
        (r'(?im)^\s*(?:\d+\.?\s*)?(?:background|related work)\b', 'Background'),
        (r'(?im)^\s*(?:\d+\.?\s*)?(?:methods?|methodology|materials?)\b', 'Methods'),
        (r'(?im)^\s*(?:\d+\.?\s*)?(?:results?|findings?)\b', 'Results'),
        (r'(?im)^\s*(?:\d+\.?\s*)?(?:discussion|analysis)\b', 'Discussion'),
        (r'(?im)^\s*(?:\d+\.?\s*)?(?:conclusions?|summary)\b', 'Conclusion'),
        (r'(?im)^\s*(?:\d+\.?\s*)?(?:references|bibliography)\b', 'References'),
    ]

    positions = []
    for pat, sname in section_patterns:
        m = re.search(pat, full_text)
        if m:
            positions.append((m.start(), sname))
    positions.sort(key=lambda x: x[0])

    chunks = []
    for i, (start_pos, sname) in enumerate(positions):
        end_pos = positions[i + 1][0] if i + 1 < len(positions) else len(full_text)
        sec_txt = full_text[start_pos:end_pos].strip()
        if len(sec_txt) > 16000:
            sec_txt = sec_txt[:16000] + "\n[... truncated ...]"
        if len(sec_txt) > 80:
            chunks.append({
                "section": sname,
                "text": sec_txt,
                "char_count": len(sec_txt),
                "estimated_tokens": len(sec_txt) // 4,
            })

    if not chunks:
        for i in range(0, len(full_text), 16000):
            part = full_text[i:i+16000].strip()
            if part:
                chunks.append({
                    "section": f"Part {len(chunks)+1}",
                    "text": part,
                    "char_count": len(part),
                    "estimated_tokens": len(part) // 4,
                })

    chunks_path = pdf_path.with_suffix(".chunks.json")
    tmp = chunks_path.with_name(f".{chunks_path.name}.tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(json.dumps({"doi": params.get("doi", ""), "chunks": chunks}, ensure_ascii=False, indent=2))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, chunks_path)

    return {
        "ok": True,
        "chunks_path": str(chunks_path),
        "total_sections": len(chunks),
        "chunks": [{"section": c["section"], "char_count": c["char_count"]} for c in chunks],
        "_learned_tip": "تقسیم مقاله به بخش‌های منطقی با سقف 4000 توکن از پر شدن Context جلوگیری می‌کند.",
    }
