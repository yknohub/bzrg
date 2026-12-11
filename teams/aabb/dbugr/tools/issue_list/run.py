import sys
sys.path.insert(0, "/srv/bzrg/teams/atsh/uac")
from funcs.issue_mgr import issue_list
def run(params: dict) -> dict:
    return {"ok": True, "issues": issue_list(kind=params.get("kind", ""), status=params.get("status", ""), limit=int(params.get("limit", 50)))}
