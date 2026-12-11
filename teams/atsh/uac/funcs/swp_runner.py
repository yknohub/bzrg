from .swp_gate import ask_uac_sync

def run_swp_cycle(mode: str = "hourly") -> str:
    gate = ask_uac_sync(f"swp:{mode}_sync")
    if not gate.get("allowed"):
        return f"⛔ متوقف شد: {gate.get('reason', 'نیازمند تایید در UAC')}"
    if mode == "run_weekly":
        import subprocess
        res = subprocess.run(
            ["python3", "/srv/bzrg/teams/atsh/swp/swp_lifecycle.py", "weekly"],
            capture_output=True, text=True, timeout=60
        )
        return "✅ بکاپ هفتگی اجرا شد." if res.returncode == 0 else f"⚠️ خطا: {res.stderr[-150:]}"
    from swp.swp_engine import run_cycle
    st = run_cycle(notify_tg=False, dry_run=False)
    return f"✅ چرخه SWP اجرا شد ({st.get('status', 'ok')})."
