import sys, json, urllib.request

channel_id = sys.argv[1]
message = sys.argv[2]

with open("../config.json") as f:
    cfg = json.load(f)

token = cfg["channels"]["discord"]["accounts"]["default"]["token"]
url = f"https://discord.com/api/v10/channels/{channel_id}/messages"
req = urllib.request.Request(
    url,
    data=json.dumps({"content": message}).encode("utf-8"),
    headers={
        "Authorization": f"Bot {token}",
        "Content-Type": "application/json",
        "User-Agent": "DiscordBot (https://ykno.ir, 1.0)"
    },
    method="POST"
)
with urllib.request.urlopen(req, timeout=10) as resp:
    print("POSTED:", resp.status)
