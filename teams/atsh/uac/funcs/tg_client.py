import json, os, urllib.request, uuid
from pathlib import Path

BOT_TOKEN = os.environ.get("UAC_BOT_TOKEN", "")
ADMIN_ID = int(os.environ.get("ADMIN_TELEGRAM_ID", "0") or 0)

def tg_call(method: str, payload: dict):
    if not BOT_TOKEN:
        return {}
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        return json.loads(urllib.request.urlopen(req, timeout=12).read().decode("utf-8"))
    except Exception:
        return {}

def tg_send_document(chat_id: int, file_path: Path, caption: str = ""):
    if not BOT_TOKEN or not file_path.exists():
        return {}
    boundary = "uac_doc_" + uuid.uuid4().hex
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n".encode(),
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n{caption}\r\n".encode(),
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"parse_mode\"\r\n\r\nHTML\r\n".encode(),
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{file_path.name}\"\r\nContent-Type: text/html\r\n\r\n".encode(),
        file_path.read_bytes(),
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument",
        data=b"".join(parts),
        headers={"Content-Type": f"multipart/related; boundary={boundary}"},
        method="POST",
    )
    try:
        return json.loads(urllib.request.urlopen(req, timeout=6).read().decode("utf-8"))
    except Exception:
        return {}
