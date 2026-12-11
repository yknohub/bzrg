#!/usr/bin/env python3
import argparse, json, sys, urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, "/srv/bzrg/pyvd")
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import get_swp_db, record_location_move
from tg_storage import TG_BOT_API_MAX_BYTES, tg_send_doc
from swp_accounts import get_account_with_secret, push_file_to_github, upload_file_to_gdrive, upload_file_via_rclone

DEST_MATRIX = {
    "audio": "tg",
    "image": "tg",
    "pdf": "drive",
    "data": "drive",
    "html": "pages",
    "doc": "github",
    "code": "github",
}

def group_pending() -> dict:
    conn = get_swp_db()
    rows = conn.execute("SELECT * FROM file_cards WHERE destination='pending' ORDER BY size_bytes DESC").fetchall()
    conn.close()
    groups = {}
    for r in rows:
        d = dict(r)
        cat = d["category"]
        rec_dest = DEST_MATRIX.get(cat, "drive")
        if rec_dest == "tg" and d["size_bytes"] > TG_BOT_API_MAX_BYTES:
            rec_dest = "drive"
        g = groups.setdefault(cat, {"recommended_dest": rec_dest, "count": 0, "total_bytes": 0, "items": []})
        g["count"] += 1
        g["total_bytes"] += d["size_bytes"]
        g["items"].append(d)
    return groups

def execute_group_destination(category: str, dest: str, decided_by: str = "admin") -> dict:
    conn = get_swp_db()
    rows = conn.execute("SELECT * FROM file_cards WHERE destination='pending' AND category=?", (category,)).fetchall()
    now = datetime.now(timezone.utc).isoformat()
    done, errors = 0, []
    for r in rows:
        fpath = r["path"]
        actual_dest = dest
        dest_url = ""
        dest_msg_id = ""
        if actual_dest == "tg":
            if int(r["size_bytes"]) > TG_BOT_API_MAX_BYTES:
                actual_dest = "drive"
            else:
                res = tg_send_doc(fpath, caption=f"{category} | {Path(fpath).name}")
                if not res.get("ok"):
                    if res.get("route_to") == "drive":
                        actual_dest = "drive"
                    else:
                        errors.append(res.get("error", "tg_err"))
                        continue
                else:
                    dest_url = res.get("dest_url", "")
                    dest_msg_id = res.get("dest_msg_id", "")
        if actual_dest == "drive":
            acc, _ = get_account_with_secret("gd-hrs1")
            res = upload_file_via_rclone("gd-hrs1", fpath) if (acc and acc.get("provider") == "rclone") else upload_file_to_gdrive("gd-hrs1", fpath)
            if not res.get("ok"):
                errors.append(res.get("error", "drive_err"))
                continue
            dest_url = str(res.get("url") or res.get("remote_path") or f"gd-hrs1:{Path(fpath).name}")
        elif actual_dest in ("github", "pages"):
            res = push_file_to_github("gh_main", fpath)
            if not res.get("ok"):
                errors.append(res.get("error", "git_err"))
                continue
            dest_url = str(res.get("url") or "")

        conn.execute(
            "UPDATE file_cards SET destination=?, dest_url=?, dest_msg_id=?, decided_by=?, decided_at=? WHERE file_id=?",
            (actual_dest, dest_url, dest_msg_id, decided_by, now, r["file_id"]),
        )
        done += 1
    conn.commit()
    conn.close()
    return {"ok": len(errors) == 0, "category": category, "dest": dest, "updated": done, "errors": errors}

def send_review_cards(groups: dict):
    for cat, info in groups.items():
        rec_d = info["recommended_dest"]
        mb = round(info["total_bytes"] / (1024 * 1024), 2)
        payload = {
            "agent": "swp_weekly_review",
            "kind": "approval",
            "target": f"swp:review:{cat}",
            "title": f"بازبینی هفتگی فایل‌ها ({cat} -> {rec_d})",
            "detail": f"دسته: {cat}\nتعداد: {info['count']} فایل ({mb} MB)\nمقصد پیشنهادی: {rec_d}",
            "send_telegram": True,
            "reply_markup": {
                "inline_keyboard": [[
                    {"text": f"✅ تایید ({rec_d})", "callback_data": f"uac:swp:rev_ok:{cat}:{rec_d}"},
                    {"text": "☁️ تغییر به Drive", "callback_data": f"uac:swp:rev_ok:{cat}:drive"},
                    {"text": "⏭️ رد فعلاً", "callback_data": f"uac:swp:rev_skip:{cat}"},
                ]]
            },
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

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    groups = group_pending()
    if not args.dry_run:
        send_review_cards(groups)
    summary = {k: {"recommended_dest": v["recommended_dest"], "count": v["count"], "total_bytes": v["total_bytes"]} for k, v in groups.items()}
    print(json.dumps({"ok": True, "dry_run": args.dry_run, "groups": summary}, ensure_ascii=False))
