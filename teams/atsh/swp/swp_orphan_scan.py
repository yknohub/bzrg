import time
import argparse, glob, json, shutil, subprocess, sys, urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import get_swp_db, _infer_category, _infer_topic_class, register_file, record_location_move, get_learned_category

SCAN_ROOTS = [
    "/srv/bzrg/teams/atsh/storage",
    "/srv/bzrg/teams/atsh/files",
    "/srv/bzrg/teams/atsh/work",
    "/srv/bzrg/teams/aabb/storage",
    "/srv/bzrg/teams/aabb/files",
    "/srv/bzrg/teams/aabb/work",
    "/srv/bzrg/teams/aabb/daily",
    "/srv/bzrg/teams/baad/storage",
    "/srv/bzrg/teams/baad/files",
    "/srv/bzrg/teams/baad/work",
    "/srv/bzrg/teams/khak/storage",
    "/srv/bzrg/teams/khak/files",
    "/srv/bzrg/teams/khak/work",
    "/srv/bzrg/backups",
]
QUARANTINE_DIR = Path("/srv/bzrg/teams/atsh/history/.quarantine")

def _is_allowed_scan_path(p: Path) -> bool:
    rp = str(p.resolve())
    for r in SCAN_ROOTS:
        if rp.startswith(str(Path(r).resolve()) + "/"):
            return True
    if rp.startswith("/tmp/bzrg_"):
        return True
    return False

def _infer_proposal(p: Path) -> tuple[str, str, str]:
    rp = str(p.resolve())
    ext = p.suffix.lower() or ".bin"
    prefix = "other"
    creator = "unknown"
    if "/muss/ment/reports" in rp:
        prefix, creator = "ment_reports", "ment"
    elif "/state/outbox" in rp:
        prefix, creator = "outbox", "gateway"
    elif "/workplace/tmp" in rp:
        prefix, creator = "workplace_tmp", "agent_tmp"
    elif "/backups/" in rp:
        prefix, creator = "backups", "backup"
    elif "/tmp/bzrg_dumps" in rp:
        prefix, creator = "tmp_dumps", "verifier"
    elif "/tmp/bzrg_" in rp:
        prefix, creator = "tmp_ccil", "temp"
    elif "/storage/" in rp:
        prefix, creator = "storage", "swp"

    cat = _infer_category(p)
    if prefix == "ment_reports" and ext in (".md", ".txt", ".json"):
        cat = "doc"
    elif prefix == "backups" and ext in (".bak", ".gz", ".tar", ".pre-rollback"):
        cat = "code" if ".py" in p.name else "other"

    pattern = f"{prefix}:{ext}"
    learned = get_learned_category(pattern)
    if learned:
        return learned["category"], pattern, creator, True
    return cat, pattern, creator, False

def scan_orphans() -> dict:
    conn = get_swp_db()
    known = {r["path"] for r in conn.execute("SELECT path FROM file_cards").fetchall()}
    known.update({r["file_path"] for r in conn.execute("SELECT file_path FROM file_ledger").fetchall()})
    conn.close()

    roots = list(SCAN_ROOTS) + sorted(glob.glob("/tmp/bzrg_*"))
    orphans = []
    auto_items = []
    seen = set()
    for r in roots:
        rp = Path(r)
        if not rp.exists():
            continue
        it = [rp] if rp.is_file() else rp.rglob("*")
        for f in it:
            if not f.is_file() or ".quarantine" in f.parts or ".git" in f.parts:
                continue
            rf = str(f.resolve())
            if rf in seen or rf in known:
                continue
            seen.add(rf)
            st = f.stat()
            prop_cat, pattern, creator, auto_cls = _infer_proposal(f)
            item = {
                "path": rf,
                "name": f.name,
                "size_bytes": st.st_size,
                "mtime": st.st_mtime,
                "proposed_category": prop_cat,
                "topic_class": _infer_topic_class(f, creator),
                "pattern": pattern,
                "inferred_creator": creator,
                "auto_classified": auto_cls,
            }
            if auto_cls:
                register_file(
                    creator, rf, policy="keep",
                    note=f"ثبت خودکار با الگوی یادگرفته‌شده ({pattern})",
                    meta={"category": prop_cat, "proposed_category": prop_cat, "topic_class": item["topic_class"], "auto_classified": True, "source_refs": ["orphan_auto"]}
                )
                auto_items.append(item)
            else:
                orphans.append(item)

    orphans.sort(key=lambda x: x["size_bytes"], reverse=True)
    return {
        "total_orphans": len(orphans),
        "total_bytes": sum(x["size_bytes"] for x in orphans),
        "top10": orphans[:10],
        "auto_classified_count": len(auto_items),
        "auto_classified": auto_items[:20],
    }

def safe_delete_orphan(file_path: str, actor: str = "uac_admin") -> dict:
    p = Path(file_path).resolve()
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": "فایل یافت نشد"}
    if not _is_allowed_scan_path(p):
        return {"ok": False, "error": "مسیر خارج از ریشه‌های مجاز SCAN_ROOTS است"}
    dst = f"gd-hrs1:ccil-cold-orphans/{int(time.time())}_{p.name}"
    rc = subprocess.run(["rclone", "copyto", str(p), dst], capture_output=True, text=True, timeout=120)
    if rc.returncode != 0:
        return {"ok": False, "error": (rc.stderr or "rclone error")[-200:]}
    conn = get_swp_db()
    has_card = conn.execute("SELECT file_id FROM file_cards WHERE path=?", (str(p),)).fetchone()
    conn.close()
    if not has_card:
        prop_cat, pattern, creator, _ = _infer_proposal(p)
        register_file(creator, str(p), policy="archive", note="ثبت پیش از حذف امن", meta={"category": prop_cat, "proposed_category": prop_cat})
    p.unlink()
    record_location_move(str(p), f"drive:{dst}", actor=actor)
    conn = get_swp_db()
    conn.execute("INSERT INTO transfer_log (ts, arm, item, ok, note) VALUES (?, 'cold-drive:orphan', ?, 1, ?)", (datetime.now(timezone.utc).isoformat(), p.name, dst))
    conn.commit()
    conn.close()
    return {"ok": True, "drive_dst": dst, "current_location": f"drive:{dst}"}

def quarantine_orphan(file_path: str, actor: str = "uac_admin") -> dict:
    p = Path(file_path).resolve()
    if not p.exists():
        return {"ok": False, "error": "فایل یافت نشد"}
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
    dst = QUARANTINE_DIR / p.name
    shutil.move(str(p), str(dst))
    record_location_move(str(p), f"quarantine:{dst}", actor=actor)
    return {"ok": True, "quarantine_path": str(dst)}

def notify_uac_orphans(res: dict):
    top10 = res.get("top10", [])
    if not top10 and not res.get("auto_classified_count"):
        return
    if top10:
        lines = [f"تعداد کل فایل‌های بی‌صاحب: {res['total_orphans']} ({round(res['total_bytes']/(1024*1024), 2)} MB)"]
        kb_rows = []
        for idx, item in enumerate(top10[:5]):
            mb = round(item["size_bytes"] / (1024 * 1024), 2)
            lines.append(f"{idx+1}. {item['name']} ({mb} MB) | پیشنهاد: {item.get('proposed_category')}")
            kb_rows.append([
                {"text": f"📝 ثبت #{idx+1}", "callback_data": f"uac:swp:orp_reg:{idx}"},
                {"text": f"✅ تایید دسته #{idx+1}", "callback_data": f"uac:swp:orp_cls_ok:{idx}"},
                {"text": f"🗑️ حذف امن #{idx+1}", "callback_data": f"uac:swp:orp_del:{idx}"},
                {"text": f"☣️ قرنطینه #{idx+1}", "callback_data": f"uac:swp:orp_qur:{idx}"},
            ])
        kb_rows.append([{"text": "📂 مشاهده همه (صفحه ۱ و ۲) در پنل SWP", "callback_data": "uac:swp:orphans:1"}])
        payload = {
            "agent": "swp_orphan_scan",
            "kind": "approval",
            "target": "swp:orphans",
            "title": f"درخواست مجوز برای {res['total_orphans']} فایل بی‌صاحب SWP",
            "detail": "\n".join(lines),
            "send_telegram": True,
            "reply_markup": {"inline_keyboard": kb_rows},
        }
        try:
            req = urllib.request.Request(
                "http://127.0.77.1:7010/uac/notify",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=4).read()
        except Exception:
            pass

    if res.get("auto_classified_count"):
        info_payload = {
            "agent": "swp_orphan_scan",
            "kind": "info",
            "target": "swp:auto_classified",
            "title": f"گزارش دسته‌بندی خودکار SWP ({res['auto_classified_count']} فایل)",
            "detail": f"{res['auto_classified_count']} فایل بر اساس الگوهای یادگرفته‌شده (hits>=3) خودکار ثبت شدند.",
            "send_telegram": False,
        }
        try:
            req = urllib.request.Request(
                "http://127.0.77.1:7010/uac/notify",
                data=json.dumps(info_payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=4).read()
        except Exception:
            pass

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    res = scan_orphans()
    if not args.dry_run:
        notify_uac_orphans(res)
    print(json.dumps({"ok": True, "dry_run": args.dry_run, "total_orphans": res["total_orphans"], "top10_count": len(res["top10"]), "auto_classified_count": res["auto_classified_count"]}, ensure_ascii=False))
