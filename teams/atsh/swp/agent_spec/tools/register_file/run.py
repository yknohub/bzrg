import sys
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import register_file

def execute(params: dict) -> dict:
    fpath = str(params.get("path") or params.get("file_path") or "").strip()
    agent = str(params.get("agent", "ops/swp")).strip()
    policy = str(params.get("policy", "keep")).strip()
    note = str(params.get("note", "")).strip()
    meta = params.get("meta") if isinstance(params.get("meta"), dict) else None
    res = register_file(agent, fpath, policy=policy, note=note, meta=meta)
    res["_learned_tip"] = "ثبت بلافاصله فایل در swp_ledger از انباشت فایل‌های بی‌صاحب روی دیسک جلوگیری می‌کند."
    return res
