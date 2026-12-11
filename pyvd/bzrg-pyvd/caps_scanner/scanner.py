#!/usr/bin/env python3
import hashlib, json, os
from datetime import datetime, timezone
from pathlib import Path

OUT_FILE = Path("/srv/bzrg/pyvd/bzrg-pyvd/caps_scanner/registry.json")

CAPABILITY_ALIASES = {
    "web_extract": "web.extract",
    "gh_search": "web.gh_search",
    "link_mapper": "web.link_map",
    "code_search": "code.search",
    "quick_audit": "audit.quick",
    "doi_lookup": "paper.doi",
    "paper_fetch": "paper.fetch",
    "paper_chunk": "paper.chunk",
    "paper_podcast": "paper.podcast",
    "doc_pack": "doc.pack",
    "text_bundle": "doc.bundle",
    "nlm_podcast": "media.podcast",
    "list_ledger": "ledger.list",
}


def scan_registry() -> dict:
    bots = {}
    for rf in sorted(Path("/srv/bzrg/bots").glob("*/roster.json")):
        try:
            d = json.loads(rf.read_text(encoding="utf-8"))
            bots[rf.parent.name] = d.get("agents", d.get("team", []))
        except Exception:
            pass

    agents = {}
    capabilities = []
    manifest_map = {}

    for ti in sorted(Path("/srv/bzrg/agents").glob("*/*/TOOLS_INDEX.json")):
        ag_dir = ti.parent
        ag_key = f"{ag_dir.parent.name}/{ag_dir.name}"
        tools = []
        try:
            tools = json.loads(ti.read_text(encoding="utf-8")).get("tools", [])
        except Exception:
            pass
        commands = []
        ui_p = ag_dir / "UI.json"
        if ui_p.exists():
            try:
                commands = list(json.loads(ui_p.read_text(encoding="utf-8")).get("commands", {}).keys())
            except Exception:
                pass
        role = ""
        md_p = ag_dir / "AGENT.md"
        if md_p.exists():
            for line in md_p.read_text(encoding="utf-8", errors="ignore").splitlines():
                if "نقش:" in line or "role:" in line.lower():
                    role = line.split(":", 1)[1].strip()
                    break
        agents[ag_key] = {"role": role, "tools": tools, "commands": commands}

        for t in tools:
            if isinstance(t, dict):
                t_name = str(t.get("name") or "").strip()
                cap_name = str(t.get("capability") or CAPABILITY_ALIASES.get(t_name, t_name)).strip()
            else:
                t_name = str(t).strip()
                cap_name = CAPABILITY_ALIASES.get(t_name, t_name)
            if not t_name:
                continue
            target = f"{ag_key}/{t_name}"
            manifest_map[cap_name] = target
            capabilities.append({
                "required_capability": cap_name,
                "owner_agent": ag_key,
                "tool": t_name,
                "target": target,
            })

    core = {"bots": bots, "agents": agents, "manifest_map": manifest_map, "capabilities": capabilities}
    caps_version = hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
    reg = {"caps_version": caps_version, "scanned_at": datetime.now(timezone.utc).isoformat(), **core}

    tmp = OUT_FILE.with_name(f".{OUT_FILE.name}.tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(json.dumps(reg, ensure_ascii=False, indent=2))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, OUT_FILE)
    return reg


if __name__ == "__main__":
    r = scan_registry()
    print(json.dumps({"ok": True, "caps_version": r["caps_version"], "bots": len(r["bots"]), "agents": len(r["agents"]), "capabilities": len(r["capabilities"])}))
