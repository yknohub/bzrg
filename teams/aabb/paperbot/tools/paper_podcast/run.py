#!/usr/bin/env python3
import importlib.util, json, urllib.parse, urllib.request
from pathlib import Path

def _get_or_provision_telegraph_token() -> str:
    spec = importlib.util.spec_from_file_location("uac_vm", "/srv/bzrg/teams/atsh/uac/funcs/vault_manager.py")
    uvm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(uvm)
    tok = uvm.get_pub_secret("pub_telegraph_token")
    if tok:
        return tok
    # ساخت خودکار اکانت Telegraph و ذخیره رمزنگاری‌شده در خزانه UAC
    qs = urllib.parse.urlencode({"short_name": "CCIL_PaperBot", "author_name": "CCIL Research"})
    req = urllib.request.Request(f"https://api.telegra.ph/createAccount?{qs}", headers={"User-Agent": "CCIL-PaperBot/1.0"})
    res = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
    tok = (res.get("result") or {}).get("access_token", "")
    if tok:
        uvm.set_pub_secret("pub_telegraph_token", tok)
    return tok

def _summary_to_nodes(title: str, chunks: list) -> list:
    nodes = [{"tag": "h3", "children": [title]}]
    total_chars = 0
    for c in chunks:
        sec = c.get("section", "Section")
        if sec.lower() == "references":
            continue
        snippet = (c.get("text") or "")[:650].strip()
        if not snippet:
            continue
        nodes.append({"tag": "h4", "children": [sec]})
        nodes.append({"tag": "p", "children": [snippet + ("..." if len(c.get("text", "")) > 650 else "")]})
        total_chars += len(snippet)
        if total_chars > 7500:
            break
    return nodes

def execute(params: dict) -> dict:
    raw_cp = str(params.get("chunks_path") or "").strip()
    chunks_path = Path(raw_cp) if raw_cp else Path("")
    title = str(params.get("title") or "CCIL Paper Summary").strip()
    if not raw_cp or str(chunks_path) == "." or not chunks_path.exists() or not chunks_path.is_file():
        return {"ok": False, "error": f"chunks_path باید فایل JSON باشد، نه دایرکتوری: {chunks_path}"}

    data = json.loads(chunks_path.read_text(encoding="utf-8"))
    chunks = data.get("chunks", [])
    if not chunks:
        return {"ok": False, "error": "هیچ بخشی در مقاله یافت نشد"}

    tok = _get_or_provision_telegraph_token()
    if not tok:
        return {"ok": False, "error": "توکن Telegraph دریافت نشد"}

    nodes = _summary_to_nodes(title, chunks)
    payload = json.dumps({
        "access_token": tok,
        "title": title[:120],
        "author_name": "CCIL PaperBot",
        "content": nodes,
        "return_content": False,
    }, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request("https://api.telegra.ph/createPage", data=payload, headers={"Content-Type": "application/json"}, method="POST")
    res = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
    if not res.get("ok"):
        return {"ok": False, "error": f"خطای Telegraph: {res.get('error', res)}"}

    return {
        "ok": True,
        "summary_url": res["result"]["url"],
        "sections_count": len(chunks),
        "nodes_count": len(nodes),
        "_learned_tip": "تبدیل چانک‌ها به آرایه Nodeهای رسمی Telegraph و ذخیره توکن در خزانه UAC بدون خطای CONTENT_FORMAT_INVALID انجام شد.",
    }
