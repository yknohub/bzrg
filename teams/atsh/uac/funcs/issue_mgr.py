import html, importlib.util, json, re, shutil, sqlite3, subprocess, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
UAC_DB = Path("/srv/bzrg/teams/atsh/history/uac.db")
ISSUES_STORAGE = Path("/srv/bzrg/storage/issues")
DBUGR_DIGEST_DIR = Path("/srv/bzrg/teams/aabb/daily/digests/dbugr")

def _conn():
    c = sqlite3.connect(UAC_DB, timeout=15.0)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=15000")
    c.execute("PRAGMA journal_mode=WAL")
    c.execute(
        "CREATE TABLE IF NOT EXISTS issues ("
        "id TEXT PRIMARY KEY, "
        "kind TEXT NOT NULL CHECK(kind IN ('bug','suggestion')), "
        "text TEXT NOT NULL, "
        "images TEXT DEFAULT '[]', "
        "ts TEXT NOT NULL, "
        "status TEXT DEFAULT 'open', "
        "refs TEXT DEFAULT '[]')"
    )
    c.commit()
    return c

def _next_issue_id(conn, kind: str) -> str:
    prefix = "BUG" if kind == "bug" else "SUG"
    day = datetime.now(TEHRAN_TZ).strftime("%Y%m%d")
    like_pat = f"{prefix}-{day}-%"
    rows = conn.execute("SELECT id FROM issues WHERE id LIKE ? ORDER BY id DESC LIMIT 1", (like_pat,)).fetchall()
    n = 1
    if rows:
        try:
            n = int(rows[0]["id"].split("-")[-1]) + 1
        except Exception:
            n = 1
    return f"{prefix}-{day}-{n:03d}"

def download_tg_photos(bot_token: str, msg: dict, issue_id: str) -> list:
    if not bot_token or not isinstance(msg, dict):
        return []
    candidates = []
    for src in (msg, msg.get("reply_to_message") or {}):
        if isinstance(src, dict):
            if src.get("photo"):
                candidates.append(src["photo"][-1].get("file_id"))
            doc = src.get("document") or {}
            if str(doc.get("mime_type", "")).startswith("image/") and doc.get("file_id"):
                candidates.append(doc["file_id"])
    saved = []
    dest_dir = ISSUES_STORAGE / issue_id
    for idx, fid in enumerate([c for c in candidates if c], 1):
        try:
            with urllib.request.urlopen(f"https://api.telegram.org/bot{bot_token}/getFile?file_id={fid}", timeout=10) as r:
                gf = json.loads(r.read().decode("utf-8"))
            fpath = (gf.get("result") or {}).get("file_path")
            if not fpath:
                continue
            ext = Path(fpath).suffix or ".jpg"
            dest_dir.mkdir(parents=True, exist_ok=True)
            out_p = dest_dir / f"img_{idx}{ext}"
            with urllib.request.urlopen(f"https://api.telegram.org/file/bot{bot_token}/{fpath}", timeout=15) as rf:
                out_p.write_bytes(rf.read())
                try:
                    _swp_ledger().register_file("dbugr", str(out_p), policy="keep", note="پیوست تصویر باگ/پیشنهاد", meta={"category": "image"})
                except Exception:
                    pass
            saved.append(str(out_p))
        except Exception:
            pass
    return saved

def create_issue(kind: str, text: str, images: list = None, bot_token: str = "", msg: dict = None) -> dict:
    kind = "bug" if kind == "bug" else "suggestion"
    text = (text or "").strip()
    if not text:
        return {"ok": False, "error": "متن خالی است."}
    c = _conn()
    iid = _next_issue_id(c, kind)
    imgs = list(images or [])
    if bot_token and msg:
        imgs.extend(download_tg_photos(bot_token, msg, iid))
    now_iso = datetime.now(TEHRAN_TZ).isoformat()
    c.execute(
        "INSERT INTO issues (id, kind, text, images, ts, status, refs) VALUES (?, ?, ?, ?, ?, 'open', '[]')",
        (iid, kind, text, json.dumps(imgs, ensure_ascii=False), now_iso),
    )
    c.commit()
    row = dict(c.execute("SELECT * FROM issues WHERE id=?", (iid,)).fetchone())
    c.close()
    row["images"] = json.loads(row["images"] or "[]")
    row["refs"] = json.loads(row["refs"] or "[]")
    return {"ok": True, "issue": row}

def issue_list(kind: str = "", status: str = "", limit: int = 50) -> list:
    c = _conn()
    q = "SELECT * FROM issues WHERE 1=1"
    params = []
    if kind in ("bug", "suggestion"):
        q += " AND kind=?"
        params.append(kind)
    if status in ("open", "fixed", "wontfix"):
        q += " AND status=?"
        params.append(status)
    q += " ORDER BY ts DESC LIMIT ?"
    params.append(int(limit))
    rows = []
    for r in c.execute(q, params).fetchall():
        d = dict(r)
        d["images"] = json.loads(d.get("images") or "[]")
        d["refs"] = json.loads(d.get("refs") or "[]")
        rows.append(d)
    c.close()
    return rows

def issue_set_status(issue_id: str, status: str) -> dict:
    if status not in ("open", "fixed", "wontfix"):
        return {"ok": False, "error": "invalid_status"}
    c = _conn()
    cur = c.execute("UPDATE issues SET status=? WHERE id=?", (status, issue_id))
    c.commit()
    ok = cur.rowcount > 0
    c.close()
    return {"ok": ok, "id": issue_id, "status": status}

def issue_export(issue_id: str = "", fmt: str = "text", kind: str = "", status: str = "") -> dict:
    if issue_id:
        c = _conn()
        r = c.execute("SELECT * FROM issues WHERE id=?", (issue_id,)).fetchone()
        c.close()
        if not r:
            return {"ok": False, "error": "not_found"}
        items = [dict(r)]
        for d in items:
            d["images"] = json.loads(d.get("images") or "[]")
            d["refs"] = json.loads(d.get("refs") or "[]")
    else:
        items = issue_list(kind=kind, status=status, limit=100)

    all_images = []
    lines = ["=== CCIL Issues Export ==="]
    html_cards = []
    for it in items:
        all_images.extend(it.get("images") or [])
        lines.append(f"[{it['id']}] ({it['kind']} | {it['status']}) {it['ts']}")
        lines.append(f"Text: {it['text']}")
        if it.get("refs"):
            lines.append(f"Refs: {json.dumps(it['refs'], ensure_ascii=False)}")
        if it.get("images"):
            lines.append(f"Images: {len(it['images'])} file(s)")
        lines.append("-" * 40)
        html_cards.append(
            f"<div class='card'><h3>{html.escape(it['id'])} ({html.escape(it['kind'])} · {html.escape(it['status'])})</h3>"
            f"<p>{html.escape(it['text'])}</p>"
            f"<small>{html.escape(it['ts'])} | refs={len(it.get('refs') or [])} | images={len(it.get('images') or [])}</small></div>"
        )

    if fmt != "pdf":
        return {"ok": True, "format": "text", "content": "\n".join(lines), "images": all_images, "count": len(items)}

    out_dir = Path("/tmp/bzrg_dumps")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(TEHRAN_TZ).strftime("%Y%m%d_%H%M%S")
    html_p = out_dir / f"issues_{stamp}.html"
    pdf_p = out_dir / f"issues_{stamp}.pdf"
    html_doc = (
        "<!doctype html><html lang='fa' dir='rtl'><head><meta charset='utf-8'>"
        "<style>body{font-family:Tahoma,sans-serif;padding:20px;line-height:1.7}.card{border:1px solid #cbd5e1;border-radius:8px;padding:12px;margin:10px 0}</style>"
        f"</head><body><h2>گزارش باگ‌ها و پیشنهادهای CCIL</h2>{''.join(html_cards)}</body></html>"
    )
    html_p.write_text(html_doc, encoding="utf-8")
    try:
        _swp_ledger().register_file("dbugr", str(html_p), policy="keep", note="گزارش HTML باگ‌ها", meta={"category": "html"})
    except Exception:
        pass
    wk = shutil.which("wkhtmltopdf")
    if wk:
        rc = subprocess.run([wk, "--quiet", str(html_p), str(pdf_p)], capture_output=True, text=True, timeout=30)
        if rc.returncode == 0 and pdf_p.exists():
            return {"ok": True, "format": "pdf", "pdf_path": str(pdf_p), "images": all_images, "count": len(items)}
    return {"ok": False, "error": "wkhtmltopdf_failed", "html_path": str(html_p), "images": all_images}

def _keywords(text: str) -> set:
    toks = re.findall(r"[a-zA-Z0-9_؀-ۿ]{3,}", (text or "").lower())
    stop = {"the", "and", "for", "with", "error", "warn", "خطا", "باگ", "است", "این", "برای"}
    return {t for t in toks if t not in stop}

def run_issue_sweep() -> dict:
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    today_teh = datetime.now(TEHRAN_TZ).strftime("%Y-%m-%d")
    events = []
    # 1. Collect ERROR/WARN from logs
    for lp in list(Path("/srv/bzrg/logs").glob("*.jsonl")) + [Path("/srv/bzrg/teams/atsh/uac/uac_errors.jsonl")]:
        if not lp.exists():
            continue
        try:
            for ln in lp.read_text(encoding="utf-8", errors="ignore").splitlines()[-500:]:
                if not ln.strip():
                    continue
                try:
                    d = json.loads(ln)
                except Exception:
                    continue
                lvl = str(d.get("level", "")).upper()
                ts = str(d.get("ts", ""))
                if lvl in ("ERROR", "WARN") and (ts.startswith(today_utc) or ts.startswith(today_teh)):
                    events.append({"src": lp.name, "ts": ts, "msg": f"{d.get('event','')} {d.get('error','')}"})
        except Exception:
            pass
    # 2. Collect A-category notifications from uac compiled db
    uac_comp = Path("/srv/bzrg/teams/atsh/history/uac_compiled.db")
    if uac_comp.exists():
        try:
            uc = sqlite3.connect(uac_comp, timeout=15.0)
            for r in uc.execute("SELECT id, title, body, ts FROM notifications WHERE category IN ('alert','A') AND ts LIKE ? LIMIT 100", (f"{today_utc}%",)).fetchall():
                events.append({"src": f"notif:{r[0]}", "ts": r[3], "msg": f"{r[1]} {r[2]}"})
            uc.close()
        except Exception:
            pass

    # 3. Keyword-match ONLY against open bugs (NEVER suggestions)
    c = _conn()
    open_bugs = c.execute("SELECT id, text, refs FROM issues WHERE kind='bug' AND status='open'").fetchall()
    matched = []
    for b in open_bugs:
        b_kw = _keywords(b["text"])
        refs = json.loads(b["refs"] or "[]")
        seen_ref = {json.dumps(x, sort_keys=True) for x in refs if isinstance(x, dict)}
        new_hits = 0
        for ev in events:
            ev_kw = _keywords(ev["msg"])
            overlap = b_kw & ev_kw
            if overlap:
                ref_obj = {"src": ev["src"], "ts": ev["ts"], "kw": sorted(overlap)[:5], "msg": ev["msg"][:160]}
                rk = json.dumps(ref_obj, sort_keys=True)
                if rk not in seen_ref:
                    refs.append(ref_obj)
                    seen_ref.add(rk)
                    new_hits += 1
        if new_hits:
            c.execute("UPDATE issues SET refs=? WHERE id=?", (json.dumps(refs, ensure_ascii=False), b["id"]))
            matched.append({"bug_id": b["id"], "new_hits": new_hits, "total_refs": len(refs)})
    c.commit()
    c.close()

    # 4. Write daily dbugr digest & register_file(category=digest)
    DBUGR_DIGEST_DIR.mkdir(parents=True, exist_ok=True)
    dig_p = DBUGR_DIGEST_DIR / f"{today_teh}.md"
    md = [
        f"# گزارش روزانه دیباگر ({today_teh})",
        f"- رویدادهای ERROR/WARN امروز: {len(events)}",
        f"- باگ‌های باز بررسی‌شده: {len(open_bugs)}",
        f"- تطبیق‌های جدید: {len(matched)}",
        "",
    ]
    for m in matched:
        md.append(f"- **{m['bug_id']}**: +{m['new_hits']} ارجاع جدید (کل={m['total_refs']})")
    dig_p.write_text("\n".join(md) + "\n", encoding="utf-8")

    try:
        sp = importlib.util.spec_from_file_location("swp_ledger", "/srv/bzrg/teams/atsh/swp/funcs/swp_ledger.py")
        sl = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(sl)
        sl.register_file("dbugr", str(dig_p), policy="keep", note="گزارش روزانه تطبیق باگ‌ها", meta={"category": "digest"})
    except Exception:
        pass
    return {"ok": True, "events": len(events), "open_bugs": len(open_bugs), "matched": matched, "digest_path": str(dig_p)}
