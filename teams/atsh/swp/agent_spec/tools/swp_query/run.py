import sys
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_ledger import query_cards

def execute(params: dict) -> dict:
    q = str(params.get("query") or params.get("q") or "").strip()
    cat = str(params.get("category") or "").strip()
    wt = str(params.get("week_tag") or "").strip()
    dest = str(params.get("destination") or "").strip()
    loc = str(params.get("location") or "").strip()
    limit = int(params.get("limit", 20))
    rows = query_cards(query=q, category=cat, week_tag=wt, destination=dest, location=loc, limit=limit)
    return {"ok": True, "count": len(rows), "cards": rows}
