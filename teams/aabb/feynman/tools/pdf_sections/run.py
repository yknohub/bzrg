import json, os, re
from pathlib import Path
from pypdf import PdfReader

OUT_DIR = Path("/srv/bzrg/storage/intel/feynman")
SEC_RE = re.compile(r"^(?:\d+\.?\s+)?(Abstract|Introduction|Background|Related Work|Methods?|Methodology|Materials?|Approach|Experiments?|Results?|Discussion|Conclusion|References)\b", re.I)

def execute(params: dict) -> dict:
    pdf_p = Path(str(params.get("pdf_path", "")).strip()).resolve()
    if not pdf_p.exists() or not str(pdf_p).startswith("/srv/bzrg/storage/"):
        return {"ok": False, "error": "pdf_not_found_in_storage"}

    reader = PdfReader(str(pdf_p))
    sections = {"Preamble": []}
    cur = "Preamble"
    for page in reader.pages[:60]:
        txt = page.extract_text() or ""
        for line in txt.splitlines():
            s = line.strip()
            if len(s) < 60 and SEC_RE.match(s):
                cur = SEC_RE.match(s).group(1).title()
                sections.setdefault(cur, [])
            else:
                sections[cur].append(s)

    compiled = {k: "\n".join(v).strip() for k, v in sections.items() if "\n".join(v).strip()}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_file = OUT_DIR / f"{pdf_p.stem}_sections.json"
    tmp = out_file.with_name(f".{out_file.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(compiled, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out_file)

    return {
        "ok": True,
        "pages": len(reader.pages),
        "sections_file": str(out_file),
        "section_names": list(compiled.keys()),
        "char_counts": {k: len(v) for k, v in compiled.items()},
    }
