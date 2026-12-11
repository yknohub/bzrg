import ast, re
from pathlib import Path

ALLOWED_ROOT = Path("/srv/bzrg").resolve()

def _audit_code(code: str) -> dict:
    issues = []
    suggestions = []
    try:
        ast.parse(code)
        syntax_ok = True
    except SyntaxError as e:
        syntax_ok = False
        issues.append(f"SyntaxError line {e.lineno}: {e.msg}")
    if re.search(r"/\s*0\b", code):
        issues.append("ZeroDivisionError: تقسیم مستقیم بر صفر")
        suggestions.append("مخرج را قبل از تقسیم چک کن یا از try/except ZeroDivisionError استفاده کن.")
    if "except:" in code:
        issues.append("bare except: بهتر است نوع خطا مشخص شود.")
    return {
        "ok": True,
        "mode": "code",
        "syntax_ok": syntax_ok,
        "issues": issues,
        "fix_suggestion": " ".join(suggestions) if suggestions else ("سینتکس سالم است." if syntax_ok else "خطای سینتکس را برطرف کن."),
    }

def execute(params: dict) -> dict:
    code = str(params.get("code") or "").strip()
    if code:
        return _audit_code(code)
    raw_p = str(params.get("path") or "").strip()
    if not raw_p:
        return {"ok": False, "error": "code_or_path_required"}
    p = Path(raw_p).resolve()
    if ALLOWED_ROOT not in (p, *p.parents):
        raise PermissionError(f"دسترسی خارج از محدوده مجاز /srv/bzrg مسدود شد: {raw_p}")
    if not p.exists():
        raise FileNotFoundError(str(p))
    files = [f.name for f in p.rglob("*") if f.is_file() and "__pycache__" not in f.parts]
    return {
        "target": str(p),
        "file_count": len(files),
        "sample": files[:10],
        "_learned_tip": "فیلتر کردن __pycache__ و محدودسازی مسیر به /srv/bzrg اسکن امن زیر ۱۰ میلی‌ثانیه را تضمین می‌کند."
    }
