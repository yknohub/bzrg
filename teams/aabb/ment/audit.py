#!/usr/bin/env python3
import json, shutil, subprocess, urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPORT_DIR = Path("/srv/bzrg/teams/aabb/daily/ment_reports")
REPORT_DIR.mkdir(parents=True, exist_ok=True)
UAC_URL = "http://127.0.77.1:7010/uac/request"
RAW_DIR = Path("/srv/bzrg/pyvd/registry/raw-en")
DB_FILE = Path("/srv/bzrg/pyvd/registry/compiled/council.db")
NULLHUB_DIR = Path("/srv/bzrg/teams/baad")
OFFLOAD_DIR = Path("/srv/bzrg/pyvd/offload/nullclaw-out")

def check_service(name):
    res = subprocess.run(["systemctl", "is-active", name], capture_output=True, text=True)
    return res.stdout.strip() == "active"

def dir_size_mb(path: Path):
    if not path.exists():
        return 0.0
    total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return round(total / (1024 * 1024), 2)

def check_registry_freshness():
    if not DB_FILE.exists():
        return False, "فایل دیتابیس council.db وجود ندارد"
    db_mtime = DB_FILE.stat().st_mtime
    for f in RAW_DIR.rglob("*"):
        if f.is_file() and f.stat().st_mtime > db_mtime + 1:
            return False, f"فایل {f.name} تغییر کرده ولی رجیستری دوباره کامپایل نشده است"
    return True, "همگام"

def check_nullhub_instances():
    expected = ["forge", "intel", "ops", "prism"]
    missing = [name for name in expected if not (NULLHUB_DIR / name / "config.json").exists()]
    return missing

def check_proxies():
    import socket
    ports = {"NL-1081": 1081, "US-1082": 1082, "GB-1083": 1083}
    res = {}
    for name, port in ports.items():
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                res[name] = True
        except Exception:
            res[name] = False
    return res

def run_audit(notify_if_issue=True):
    total, used, free = shutil.disk_usage("/")
    mem_lines = Path("/proc/meminfo").read_text().splitlines()
    mem_kv = {l.split(":")[0]: int(l.split(":")[1].strip().split()[0]) for l in mem_lines if ":" in l}
    ram_tot_mb = round(mem_kv.get("MemTotal", 0) / 1024, 1)
    ram_avail_mb = round(mem_kv.get("MemAvailable", 0) / 1024, 1)
    ram_used_pct = round(((ram_tot_mb - ram_avail_mb) / max(1, ram_tot_mb)) * 100, 1)
    free_gb = round(free / (1024**3), 2)
    used_pct = round((used / total) * 100, 1)

    services = {
        "codr0": check_service("codr0"),
        "bzrg-uac": check_service("bzrg-uac"),
        "bzrg-gate": check_service("bzrg-gate"),
        "bzrg-gate-ux": check_service("bzrg-gate-ux"),
        "nullclaw": check_service("nullclaw"),
        "bzrg-maus-adapter": check_service("bzrg-maus-adapter"),
        "openmausbot": check_service("openmausbot"),
        "bzrg-mcp-hub": check_service("bzrg-mcp-hub"),
        "bzrg-muss-spokesperson": check_service("bzrg-muss-spokesperson"),
        "9router": check_service("9router"),
    }

    reg_ok, reg_msg = check_registry_freshness()
    proxies = check_proxies()
    missing_instances = check_nullhub_instances()
    offload_mb = dir_size_mb(OFFLOAD_DIR)

    issues = [f"سرویس {k} غیرفعال است" for k, v in services.items() if not v]
    issues.extend([f"پروکسی {k} قطع است" for k, v in proxies.items() if not v])
    if free_gb < 1.5:
        issues.append(f"فضای آزاد دیسک کم است ({free_gb} GB)")
    if not reg_ok:
        issues.append(reg_msg)
    if missing_instances:
        issues.append(f"اینستنس‌های NullHub ناقص هستند: {', '.join(missing_instances)}")
    if offload_mb > 300:
        issues.append(f"حجم پوشه خروجی‌ها ({offload_mb} MB) بالا رفته و نیاز به تخلیه دارد")

    report = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "guardian": "ment (@nulment)",
        "disk": {"used_percent": used_pct, "free_gb": free_gb},
        "ram": {"used_percent": ram_used_pct, "available_mb": ram_avail_mb, "total_mb": ram_tot_mb},
        "offload_size_mb": offload_mb,
        "services": services,
        "proxies": proxies,
        "nullhub_missing": missing_instances,
        "registry_status": reg_msg,
        "issues": issues,
    }
    (REPORT_DIR / "latest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if issues and notify_if_issue:
        payload = {
            "title": "گزارش نگهبانی ment (@nulment)",
            "detail": "\n".join(f"• {i}" for i in issues),
            "dav_note": f"فضای آزاد: {free_gb} GB | حجم خروجی‌ها: {offload_mb} MB. اقدام اصلاحی فقط پس از تایید UAC انجام شود.",
            "agent": "muss/ment",
            "target": "server-nullhub-guard",
            "risk": "YELLOW",
        }
        req = urllib.request.Request(
            UAC_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=8)
        except Exception:
            pass

    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    run_audit(notify_if_issue=True)

def collect_structural_suggestions() -> list[str]:
    dig_root = Path("/srv/bzrg/teams/aabb/daily/digests")
    out = []
    if not dig_root.exists():
        return out
    for md in sorted(dig_root.rglob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]:
        txt = md.read_text(encoding="utf-8", errors="ignore")
        if "## پیشنهادهای ساختاری" in txt:
            sec = txt.split("## پیشنهادهای ساختاری", 1)[1].split("## ", 1)[0].strip()
            if sec:
                out.append(f"[{md.parent.name}/{md.name}] {sec[:200]}")
    return out
