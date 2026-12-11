import sys
sys.path.insert(0, "/srv/bzrg/teams/atsh/uac")
from funcs.issue_mgr import issue_export
def run(params: dict) -> dict:
    return issue_export(issue_id=params.get("issue_id", ""), fmt=params.get("format", "text"), kind=params.get("kind", ""), status=params.get("status", ""))
