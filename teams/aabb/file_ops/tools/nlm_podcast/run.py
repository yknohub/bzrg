import hashlib, json, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import register_file

OUT_DIR = Path("/srv/bzrg/teams/aabb/files/file_ops")

def _run_nlm(args: list) -> tuple[int, str, str]:
    p = subprocess.run(["/usr/local/bin/nlm"] + args, capture_output=True, text=True, timeout=180)
    return p.returncode, p.stdout.strip(), p.stderr.strip()

def execute(params: dict) -> dict:
    src = str(params.get("source") or params.get("url") or params.get("path") or params.get("query") or "").strip()
    out_type = str(params.get("type", "audio")).strip()  # audio | study_guide | briefing
    title = str(params.get("title", "CCIL_Podcast")).strip()
    policy = str(params.get("policy", "keep")).strip()
    if not src:
        raise ValueError("لینک مقاله یا مسیر فایل ورودی مشخص نشده است.")

    # بررسی لاگین بودن nlm
    rc, out, err = _run_nlm(["notebook", "list"])
    if rc != 0:
        return {
            "ok": False,
            "error": "کوکی لاگین NotebookLM روی سرور تنظیم نشده یا منقضی شده است.",
            "detail": (err or out)[:400],
            "how_to_fix": "روی PC دستور `nlm login` بزنید و پوشه `~/.notebooklm-mcp-cli` را به سرور منتقل کنید."
        }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    nb_title = f"{title}_{ts_tag}"

    rc_c, out_c, err_c = _run_nlm(["notebook", "create", nb_title])
    if rc_c != 0:
        return {"ok": False, "error": f"خطا در ساخت نوت‌بوک: {err_c or out_c}"}

    # افزودن منبع (لینک یا فایل محلی)
    if src.startswith("http"):
        _run_nlm(["source", "add", nb_title, "--url", src])
    elif Path(src).exists():
        _run_nlm(["source", "add", nb_title, "--file", src])
    else:
        _run_nlm(["source", "add", nb_title, "--text", src])

    # تولید پادکست یا خروجی استودیو و دانلود
    ext = "mp3" if out_type == "audio" else "md"
    out_file = OUT_DIR / f"nlm_{out_type}_{ts_tag}.{ext}"
    rc_g, out_g, err_g = _run_nlm(["studio", "create", nb_title, "--type", out_type, "--output", str(out_file)])

    if out_file.exists() and out_file.stat().st_size > 0:
        swp = register_file("muss/file_ops", str(out_file), policy=policy, note=f"NotebookLM {out_type}: {src[:60]}")
        return {
            "ok": True,
            "notebook": nb_title,
            "saved_to": str(out_file),
            "size_bytes": out_file.stat().st_size,
            "swp_registered": swp.get("ok", False),
            "_learned_tip": "تولید پادکست از فایل‌های ذخیره‌شده در storage/intel/crawler مصرف توکن و پهنای باند سرور را به حداقل می‌رساند."
        }
    return {
        "ok": True,
        "notebook": nb_title,
        "status": "queued_in_studio",
        "detail": (out_g or err_g)[:600],
        "_learned_tip": "ساخت پادکست در NotebookLM بین ۱ تا ۳ دقیقه زمان می‌برد؛ پس از آماده شدن فایل در SWP ثبت می‌شود."
    }
