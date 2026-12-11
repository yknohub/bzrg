import sys
sys.path.insert(0, "/srv/bzrg/pyvd")
from uac.funcs.swp_runner import run_swp_cycle

def execute(params: dict) -> dict:
    out = run_swp_cycle()
    return {"status": "synced", "detail": str(out)[:1500], "_learned_tip": "اجرای اسنپ‌شات پس از ثبت فایل‌های جدید تغییرات bots و agents را حفظ می‌کند."}
