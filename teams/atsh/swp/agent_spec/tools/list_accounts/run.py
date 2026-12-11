import sys
sys.path.insert(0, "/srv/bzrg/teams/atsh/swp/funcs")
from swp_accounts import list_accounts

def execute(params: dict) -> dict:
    accs = list_accounts()
    return {
        "count": len(accs),
        "accounts": accs,
        "_learned_tip": "بررسی وضعیت token_ready قبل از اجرای سینک از خطاهای احراز هویت جلوگیری می‌کند."
    }
