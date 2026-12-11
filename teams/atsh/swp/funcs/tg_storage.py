import json, mimetypes, sys, uuid, urllib.request
from datetime import datetime, timezone
from pathlib import Path

TG_BOT_API_MAX_BYTES = 50 * 1024 * 1024  # 50 MB Bot API limit
INBOUND_DIR = Path("/srv/bzrg/storage/inbound")

if "/srv/bzrg/teams/atsh/swp/funcs" not in sys.path:
    sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import get_swp_db, register_file, record_location_move

def _get_storage_creds() -> tuple[str, str]:
    if "/srv/bzrg/pyvd" not in sys.path:
        sys.path.insert(0, "/srv/bzrg/pyvd")
    from uac.funcs.vault_manager import get_pub_secret
    tok = get_pub_secret("pub_storage_bot_token") or ""
    ch_id = get_pub_secret("pub_storage_channel_id") or ""
    return tok.strip(), ch_id.strip()

def _get_group_id() -> str:
    conn = get_swp_db()
    row = conn.execute("SELECT v FROM runtime_kv WHERE k='pub_storage_group_id'").fetchone()
    conn.close()
    return (row[0] if row and row[0] else "").strip()

def _build_tme_url(chat_id: str, msg_id: int) -> str:
    s = str(chat_id).strip()
    if s.startswith("-100"):
        s = s[4:]
    elif s.startswith("-"):
        s = s[1:]
    return f"https://t.me/c/{s}/{msg_id}" if s.isdigit() else ""

def build_caption(card: dict) -> str:
    fid = card.get("file_id", "fc_?")
    cat = card.get("category", "doc")
    top = card.get("topic_class", "sayer")
    wk = card.get("week_tag", "")
    try:
        refs = json.loads(card.get("source_refs") or "[]")
        src = refs[0] if refs else card.get("created_by", "swp")
    except Exception:
        src = card.get("created_by", "swp")
    pol = card.get("policy", "keep")
    return f"📄 {fid} | {cat} | {top} | {wk} | {src} | policy:{pol}"[:1000]

def _tg_json(tok: str, method: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{tok}/{method}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    return json.loads(urllib.request.urlopen(req, timeout=20).read().decode("utf-8"))

def tg_send_doc(file_path: str, caption: str = "", card: dict = None, actor: str = "tg_storage") -> dict:
    p = Path(file_path)
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"فایل یافت نشد: {file_path}"}
    size_b = p.stat().st_size
    if size_b > TG_BOT_API_MAX_BYTES:
        return {"ok": False, "error": "exceeds_50mb_tg_limit", "route_to": "drive", "size_bytes": size_b}
    if not card:
        reg = register_file(actor, str(p), policy="tg_offload", note="ثبت خودکار پیش از آپلود تلگرام")
        card = reg.get("card") or {}
    final_cap = caption or build_caption(card)

    tok, ch_id = _get_storage_creds()
    if not tok or not ch_id:
        return {"ok": False, "error": "missing_storage_vault_creds (pub_storage_bot_token / pub_storage_channel_id)", "caption_preview": final_cap}

    boundary = f"----CCILSWP{uuid.uuid4().hex}"
    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    parts = []
    for k, v in [("chat_id", ch_id), ("caption", final_cap)]:
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{p.name}\"\r\nContent-Type: {ctype}\r\n\r\n".encode("utf-8"))
    parts.append(p.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req = urllib.request.Request(
        f"https://api.telegram.org/bot{tok}/sendDocument",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        res = json.loads(urllib.request.urlopen(req, timeout=60).read().decode("utf-8"))
        if not res.get("ok"):
            return {"ok": False, "error": res.get("description", "tg_error")}
        msg_id = res["result"]["message_id"]
        url = _build_tme_url(ch_id, msg_id)
        conn = get_swp_db()
        conn.execute(
            "UPDATE file_cards SET destination='tg', dest_url=?, dest_msg_id=?, decided_by=?, decided_at=? WHERE file_id=?",
            (url, str(msg_id), actor, datetime.now(timezone.utc).isoformat(), card["file_id"]),
        )
        conn.commit(); conn.close()
        record_location_move(card["file_id"], f"tg:{url}", actor=actor)
        return {"ok": True, "dest_msg_id": str(msg_id), "dest_url": url, "caption": final_cap}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def copy_to_topic(msg_id: int, topic_name: str, group_id: str = "") -> dict:
    tok, ch_id = _get_storage_creds()
    gid = (group_id or _get_group_id()).strip()
    if not tok or not ch_id or not gid:
        return {"ok": False, "error": "missing_creds_or_group_id"}
    conn = get_swp_db()
    row = conn.execute("SELECT v FROM runtime_kv WHERE k='tg_topic_map'").fetchone()
    tmap = json.loads(row[0]) if row and row[0] else {}
    thread_id = tmap.get(topic_name)
    if not thread_id:
        cr = _tg_json(tok, "createForumTopic", {"chat_id": gid, "name": topic_name[:120]})
        if not cr.get("ok"):
            conn.close()
            return {"ok": False, "error": cr.get("description", "createForumTopic_failed")}
        thread_id = cr["result"]["message_thread_id"]
        tmap[topic_name] = thread_id
        conn.execute("INSERT INTO runtime_kv (k, v) VALUES ('tg_topic_map', ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (json.dumps(tmap, ensure_ascii=False),))
        conn.commit()
    conn.close()
    cp = _tg_json(tok, "copyMessage", {"chat_id": gid, "from_chat_id": ch_id, "message_id": int(msg_id), "message_thread_id": int(thread_id)})
    return {"ok": bool(cp.get("ok")), "thread_id": thread_id, "result": cp.get("result")}

def pin_weekly_index() -> dict:
    conn = get_swp_db()
    counts = {r["topic_class"]: r["c"] for r in conn.execute("SELECT topic_class, COUNT(*) c FROM file_cards GROUP BY topic_class").fetchall()}
    recent = [dict(r) for r in conn.execute("SELECT file_id, path, topic_class, dest_url FROM file_cards WHERE dest_url!='' ORDER BY created_at DESC LIMIT 10").fetchall()]
    conn.close()
    lines = ["📌 <b>ایندکس هفتگی انبار رسانه SWP</b>", "• شمارش موضوعی: " + ", ".join(f"{k}={v}" for k, v in counts.items()), ""]
    for r in recent:
        lines.append(f"• <code>{r['file_id']}</code> [{r['topic_class']}] → {r['dest_url']}")
    text = "\n".join(lines)
    tok, ch_id = _get_storage_creds()
    if not tok or not ch_id:
        return {"ok": False, "error": "missing_storage_vault_creds", "preview": text}
    sm = _tg_json(tok, "sendMessage", {"chat_id": ch_id, "text": text, "parse_mode": "HTML"})
    if sm.get("ok"):
        mid = sm["result"]["message_id"]
        _tg_json(tok, "pinChatMessage", {"chat_id": ch_id, "message_id": mid, "disable_notification": True})
        return {"ok": True, "pinned_msg_id": mid}
    return {"ok": False, "error": sm}

def handle_storage_inbound(update: dict) -> dict:
    msg = update.get("message") or {}
    cid = (msg.get("chat") or {}).get("id")
    if not msg or not cid:
        return {"ok": False, "error": "no_message"}
    f_obj = msg.get("document") or msg.get("audio") or (msg.get("photo")[-1] if msg.get("photo") else None)
    if not f_obj:
        return {"ok": False, "error": "no_media_attachment"}
    tok, _ = _get_storage_creds()
    if not tok:
        return {"ok": False, "error": "missing_storage_bot_token"}
    gf = _tg_json(tok, "getFile", {"file_id": f_obj["file_id"]})
    if not gf.get("ok"):
        return {"ok": False, "error": "getFile_failed"}
    fpath = gf["result"]["file_path"]
    fname = f_obj.get("file_name") or Path(fpath).name or f"{f_obj['file_id']}.bin"
    INBOUND_DIR.mkdir(parents=True, exist_ok=True)
    local_p = INBOUND_DIR / fname
    with urllib.request.urlopen(f"https://api.telegram.org/file/bot{tok}/{fpath}", timeout=60) as r:
        local_p.write_bytes(r.read())
    reg = register_file("storage_inbound", str(local_p), policy="keep", note="دریافت مستقیم از DM بات انبار", meta={"source_refs": [f"tg_dm:{cid}"]})
    card = reg.get("card") or {}
    _tg_json(tok, "sendMessage", {
        "chat_id": cid,
        "text": f"✅ ثبت در انبار SWP:\n<code>{card.get('file_id')}</code> | دسته: <b>{card.get('category')}</b> | موضوع: <b>{card.get('topic_class')}</b>\nمسیر: <code>{local_p}</code>",
        "parse_mode": "HTML",
    })
    return {"ok": True, "card": card}

def _copy_msg_with_fallback(tok_primary: str, ch_id: str, dest_chat_id, msg_id: int) -> dict:
    tok_storage, _ = _get_storage_creds()
    tokens = []
    if tok_primary:
        tokens.append(tok_primary)
    if tok_storage and tok_storage not in tokens:
        tokens.append(tok_storage)
    last_err = "no_bot_token"
    for tk in tokens:
        try:
            cp = _tg_json(tk, "copyMessage", {
                "chat_id": dest_chat_id,
                "from_chat_id": ch_id,
                "message_id": int(msg_id),
            })
            if cp.get("ok"):
                return {"ok": True, "result": cp.get("result"), "via": "primary" if tk == tok_primary else "storage"}
            last_err = cp.get("description", "copyMessage_failed")
        except Exception as e:
            last_err = str(e)
    return {"ok": False, "error": last_err}

def copy_card_to_chat(chat_id, file_id: str, bot_token: str = "") -> dict:
    tok_storage, ch_id = _get_storage_creds()
    if not ch_id:
        return {"ok": False, "error": "missing_storage_channel_id"}
    conn = get_swp_db()
    row = conn.execute("SELECT file_id, path, topic_class, dest_msg_id, dest_url FROM file_cards WHERE file_id=?", (file_id,)).fetchone()
    conn.close()
    if not row:
        return {"ok": False, "error": f"card_not_found:{file_id}"}
    dmid = (row["dest_msg_id"] or "").strip()
    if not dmid.isdigit():
        return {"ok": False, "error": f"no_dest_msg_id:{file_id}", "dest_url": row["dest_url"] or ""}
    cp = _copy_msg_with_fallback(bot_token, ch_id, chat_id, int(dmid))
    return {"ok": cp.get("ok"), "file_id": file_id, "dest_msg_id": dmid, "path": row["path"], **cp}

def fetch_and_forward(chat_id, query: str, limit: int = 5, bot_token: str = "") -> dict:
    from swp_ledger import query_cards
    _, ch_id = _get_storage_creds()
    if not ch_id:
        return {"ok": False, "error": "missing_storage_channel_id", "copied": []}
    q = (query or "").strip()
    cards = query_cards(query=q, limit=max(limit * 3, 15))
    if q and ":" not in q:
        extra = query_cards(topic_class=q.lower(), limit=max(limit * 3, 15))
        seen = {c["file_id"] for c in cards}
        for c in extra:
            if c["file_id"] not in seen:
                cards.append(c)
                seen.add(c["file_id"])

    tg_cards = [c for c in cards if (c.get("dest_msg_id") or "").strip().isdigit()][:limit]
    if not tg_cards:
        return {"ok": True, "count": 0, "copied": [], "errors": [], "message": "no_tg_cards_matched"}

    copied = []
    errors = []
    for c in tg_cards:
        dmid = int(c["dest_msg_id"].strip())
        cp = _copy_msg_with_fallback(bot_token, ch_id, chat_id, dmid)
        if cp.get("ok"):
            copied.append({"file_id": c["file_id"], "dest_msg_id": dmid, "new_msg_id": (cp.get("result") or {}).get("message_id"), "topic_class": c.get("topic_class")})
        else:
            errors.append({"file_id": c["file_id"], "dest_msg_id": dmid, "error": cp.get("error")})
    return {"ok": len(copied) > 0 or len(errors) == 0, "count": len(copied), "copied": copied, "errors": errors}
