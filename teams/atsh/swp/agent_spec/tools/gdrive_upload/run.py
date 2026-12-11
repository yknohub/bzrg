import sys
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_accounts import get_account_with_secret, upload_file_to_gdrive, upload_file_via_rclone

def execute(params: dict) -> dict:
    alias = str(params.get("alias", "gd-hrs1")).strip()
    fpath = str(params.get("path") or params.get("file_path") or "").strip()
    subpath = str(params.get("remote_path", "")).strip()
    acc, _ = get_account_with_secret(alias)
    if acc and acc.get("provider") == "rclone":
        res = upload_file_via_rclone(alias, fpath, remote_subpath=subpath)
    else:
        res = upload_file_to_gdrive(alias, fpath)
    res["_learned_tip"] = "استفاده از rclone برای Google Drive تمدید خودکار refresh_token را بدون انقضا تضمین می‌کند."
    return res
