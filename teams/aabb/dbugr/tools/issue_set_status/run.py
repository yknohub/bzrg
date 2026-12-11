import sys
sys.path.insert(0, "/srv/bzrg/teams/atsh/uac")
from funcs.issue_mgr import issue_set_status
def run(params: dict) -> dict:
    return issue_set_status(params.get("issue_id", ""), params.get("status", "open"))
