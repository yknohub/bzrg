import subprocess
from pathlib import Path
from .battery_tehran import get_active_channel
from .dbg_mgr import get_recent_changes_and_history, load_dbg_state, log_dbg_event

def inspect_target(raw_path: str) -> str:
    p = Path(raw_path.strip() or "/srv/bzrg")
    log_dbg_event("inspect", str(p), "بازرسی مسیر توسط UAC")
    if not p.exists():
        return f"❌ مسیر پیدا نشد: <code>{p}</code>"
    if p.is_file():
        txt = p.read_text(encoding="utf-8", errors="replace")
        head = txt[:3500]
        more = f"\n\n<i>... ({len(txt)} کاراکتر کل فایل)</i>" if len(txt) > 3500 else ""
        return f"📄 <b>[فایل: {p}]</b>\n<pre>{head.replace('<', '&lt;').replace('>', '&gt;')}</pre>{more}"

    files = [f for f in sorted(p.rglob("*")) if f.is_file() and "__pycache__" not in f.parts]
    py_files = [str(f) for f in files if f.suffix == ".py"]
    syntax_msg = "✅ بدون خطای سینتکس"
    if py_files:
        chk = subprocess.run(["python3", "-m", "py_compile", *py_files[:40]], capture_output=True, text=True)
        if chk.returncode != 0:
            syntax_msg = f"⚠️ خطای سینتکس:\n<pre>{(chk.stderr or '')[:800]}</pre>"

    tree = "\n".join(f"• <code>{f.relative_to(p)}</code> ({f.stat().st_size}B)" for f in files[:35])
    if len(files) > 35:
        tree += f"\n<i>... و {len(files) - 35} فایل دیگر</i>"
    return f"🔍 <b>[بازرسی پوشه: {p}]</b>\nتعداد فایل: <b>{len(files)}</b> | {syntax_msg}\n\n{tree}"

def read_service_logs(svc: str) -> str:
    s = svc.strip() or "bzrg-uac"
    log_dbg_event("logs", s, "خواندن لاگ سرویس")
    res = subprocess.run(["journalctl", "-u", s, "-n", "25", "--no-pager"], capture_output=True, text=True)
    out = (res.stdout or res.stderr or "خالی").strip()[-3400:]
    return f"📋 <b>[لاگ سرویس: {s}]</b>\n<pre>{out.replace('<', '&lt;').replace('>', '&gt;')}</pre>"

def sys_overview() -> str:
    st_dbg = load_dbg_state()
    mode_badge = "🔥 <b>dbugr(root)</b> <i>(دسترسی کل سرور + قفل مسیرهای حساس)</i>" if st_dbg["mode"] == "dbugr(root)" else "🛡️ <b>dbg</b> <i>(محدود به پوشه پروژه)</i>"
    prot_txt = ", ".join(f"<code>{x}</code>" for x in st_dbg.get("protected_paths", [])) or "ندارد"
    svcs = ["bzrg-uac", "bzrg-mcp-hub", "codr0", "bzrg-muss-spokesperson"]
    lines = [
        f"🛠️ <b>[پنل دیباگر و بازرس سرور]</b>",
        f"🎛️ <b>وضعیت فعلی دیباگر:</b> {mode_badge}",
        f"📁 <b>پروژه فعال (حالت dbugr):</b> <code>{st_dbg['project_scope']}</code>",
        f"🔒 <b>مسیرهای حساس (نیازمند اجازه+اطلاع):</b> {prot_txt}",
        f"📡 <b>کانال فعال MCP:</b> <b>{get_active_channel()}</b>\n",
    ]
    for s in svcs:
        st = subprocess.run(["systemctl", "is-active", s], capture_output=True, text=True).stdout.strip()
        lines.append(f"{'🟢' if st == 'active' else '🔴'} <code>{s}</code>: <b>{st}</b>")
    lines.append("\n<b>دستورهای سریع:</b>\n• <code>/dbugr</code> یا <code>/dbugrroot</code> (تغییر حالت)\n• <code>/scope /مسیر/پروژه</code> (تعیین پروژه)\n• <code>/protect /مسیر/حساس</code> (افزودن مسیر حساس)\n• <code>/fix /مسیر | توضیح</code>")
    return "\n".join(lines)

def debug_kb() -> dict:
    st_dbg = load_dbg_state()
    is_root = st_dbg["mode"] == "dbugr(root)"
    return {"inline_keyboard": [
        [
            {"text": ("✅ 🛡️ dbugr (پروژه‌ای)" if not is_root else "🛡️ dbugr (پروژه‌ای)"), "callback_data": "uac:dbgmode:dbg"},
            {"text": ("✅ 🔥 dbugr(root)" if is_root else "🔥 dbugr(root)"), "callback_data": "uac:dbgmode:root"},
        ],
        [
            {"text": "📁 تغییر مسیر پروژه", "callback_data": "uac:dbgask:scope"},
            {"text": "🔒 افزودن مسیر حساس", "callback_data": "uac:dbgask:protect"},
        ],
        [
            {"text": "📜 هیستوری و تغییرات اخیر", "callback_data": "uac:dbghist"},
            {"text": "🧪 تست خودکار سیستم", "callback_data": "uac:selftest"},
        ],
        [{"text": "🔄 بروزرسانی", "callback_data": "uac:debug:home"}, {"text": "🏠 خانه", "callback_data": "uac:menu:home"}],
    ]}

def render_dbg_history() -> str:
    data = get_recent_changes_and_history(10)
    h_lines = [f"• <code>{x['ts_ir'][11:]}</code> [<b>{x['kind']}</b>] <code>{x['target']}</code>" for x in data["recent_debug_history"][-8:]] or ["<i>خالی</i>"]
    f_lines = [f"• <code>{f}</code>" for f in data["recently_modified_files"][:10]] or ["<i>تغییری در ۲ ساعت اخیر نبوده</i>"]
    return f"📜 <b>[هیستوری دیباگر و فایل‌های تغییریافته اخیر]</b>\n\n<b>آخرین دستورها:</b>\n" + "\n".join(h_lines) + "\n\n<b>فایل‌های تغییریافته اخیر:</b>\n" + "\n".join(f_lines)

def run_selftest() -> str:
    from .gate_eval import evaluate_request
    log_dbg_event("selftest", "system", "اجرای تست خودکار سیستم")
    checks = []
    py_files = [str(f) for f in Path("/srv/bzrg/pyvd").rglob("*.py") if "__pycache__" not in f.parts]
    chk = subprocess.run(["python3", "-m", "py_compile", *py_files[:80]], capture_output=True, text=True)
    checks.append(f"{'✅' if chk.returncode == 0 else '❌'} کامپایل و سینتکس کدها ({len(py_files)} فایل)")
    res_fake = evaluate_request({"agent": "dav", "route": "write-selftest", "approval_id": "مجاز"})
    checks.append(f"{'✅' if not res_fake.get('allowed') else '❌'} تست امنیتی گیت (مسدودسازی شناسه جعلی)")
    st_dbg = load_dbg_state()
    checks.append(f"🎛️ حالت دیباگر فعال: <b>{st_dbg['mode']}</b> (<code>{st_dbg['project_scope']}</code>)")
    for s in ("bzrg-uac", "bzrg-mcp-hub", "codr0", "bzrg-muss-spokesperson"):
        st = subprocess.run(["systemctl", "is-active", s], capture_output=True, text=True).stdout.strip()
        checks.append(f"{'✅' if st == 'active' else '❌'} سرویس <code>{s}</code>: <b>{st}</b>")
    return "🧪 <b>[نتیجه تست خودکار سیستم · Self-Test]</b>\n\n" + "\n".join(checks)
