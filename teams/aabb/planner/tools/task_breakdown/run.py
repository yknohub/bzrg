def execute(params: dict) -> dict:
    goal = str(params.get("goal", "")).strip()
    return {"goal": goal, "steps": ["۱. بررسی فایل‌های مرتبط", "۲. طراحی تغییر حداقلی", "۳. تست سینتکس و اجرا"], "_learned_tip": "تقسیم تسک به ۳ گام استاندارد مانع از تغییرات ناگهانی در سرور می‌شود."}
