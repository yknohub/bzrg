import importlib.util, os, json, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path

AGENTS_ROOT = Path("/srv/bzrg/teams/aabb")
UAC_GATE_URL = "http://127.0.77.1:7010/api/v1/gate"

def check_uac_permission(agent_name: str, tool_name: str, approval_id: str = "") -> dict:
    payload = {"agent": agent_name, "route": f"tool:{tool_name}"}
    if approval_id:
        payload["approval_id"] = approval_id
    req = urllib.request.Request(
        UAC_GATE_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        return json.loads(urllib.request.urlopen(req, timeout=8).read().decode("utf-8"))
    except Exception as e:
        return {"allowed": False, "reason": f"UAC unreachable: {e}"}

def record_learning(tool_dir: Path, ok: bool, elapsed_ms: int, tip: str = ""):
    ldir = tool_dir / "learned"
    ldir.mkdir(parents=True, exist_ok=True)
    hist_f = ldir / "history.jsonl"
    scores_f = ldir / "scores.json"
    bp_f = ldir / "best_practices.md"

    rec = {"ts": datetime.now(timezone.utc).isoformat(), "ok": ok, "ms": elapsed_ms, "tip": tip}
    with hist_f.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    try:
        scores = json.loads(scores_f.read_text(encoding="utf-8")) if scores_f.exists() else {"runs": 0, "wins": 0, "rules": {}}
    except Exception:
        scores = {"runs": 0, "wins": 0, "rules": {}}
    scores["runs"] += 1
    if ok:
        scores["wins"] += 1
    if tip:
        cur = scores["rules"].get(tip, 0)
        scores["rules"][tip] = cur + (1 if ok else -2)
        # هرس خودکار قوانین ضعیف و نگه داشتن حداکثر 10 قانون برتر
        valid = {k: v for k, v in scores["rules"].items() if v > -2}
        top10 = dict(sorted(valid.items(), key=lambda x: x[1], reverse=True)[:10])
        scores["rules"] = top10
        lines = ["# بهترین روش‌های یادگرفته‌شده (Auto-Pruned Top 10)\n"]
        for r_txt, sc in top10.items():
            lines.append(f"- [امتیاز {sc}] {r_txt}")
        _t = bp_f.with_name(f".{bp_f.name}.tmp.{os.getpid()}"); _t.write_text("\n".join(lines) + "\n", encoding="utf-8"); os.replace(_t, bp_f)

    _ts = scores_f.with_name(f".{scores_f.name}.tmp.{os.getpid()}"); _ts.write_text(json.dumps(scores, ensure_ascii=False, indent=2), encoding="utf-8"); os.replace(_ts, scores_f)

def run_agent_tool(dept: str, agent: str, tool: str, params: dict = None, approval_id: str = "") -> dict:
    gate = check_uac_permission(agent, tool, approval_id)
    if not gate.get("allowed"):
        return {"ok": False, "blocked_by_uac": True, "gate": gate}

    tdir = (AGENTS_ROOT / dept / agent / "tools" / tool).resolve()
    if AGENTS_ROOT.resolve() not in tdir.parents:
        return {"ok": False, "error": "Invalid tool path"}
    run_py = tdir / "run.py"
    if not run_py.exists():
        return {"ok": False, "error": f"Tool not found: {dept}/{agent}/{tool}"}

    spec = importlib.util.spec_from_file_location(f"{agent}_{tool}", str(run_py))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    t0 = time.perf_counter()
    try:
        res = mod.execute(params or {})
        ms = int((time.perf_counter() - t0) * 1000)
        record_learning(tdir, True, ms, tip=res.get("_learned_tip", ""))
        return {"ok": True, "elapsed_ms": ms, "result": res}
    except Exception as e:
        ms = int((time.perf_counter() - t0) * 1000)
        record_learning(tdir, False, ms)
        return {"ok": False, "elapsed_ms": ms, "error": str(e)}
