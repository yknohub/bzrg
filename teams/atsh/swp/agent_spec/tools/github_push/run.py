import sys
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_accounts import push_file_to_github

def execute(params: dict) -> dict:
    alias = str(params.get("alias", "gh_main")).strip()
    fpath = str(params.get("path") or params.get("file_path") or "").strip()
    rname = str(params.get("repo_name", "")).strip()
    rpath = str(params.get("remote_path", "")).strip()
    msg = str(params.get("message", "")).strip()
    res = push_file_to_github(alias, fpath, remote_path=rpath, commit_msg=msg, repo_name=rname)
    res["_learned_tip"] = "ساخت خودکار مخزن در اولین پوش نیاز به ایجاد دستی ریپو در پنل گیت‌هاب را از بین می‌برد."
    return res
