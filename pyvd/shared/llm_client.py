#!/usr/bin/env python3
import json, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone
from pathlib import Path

UAC_URL = "http://127.0.77.1:7010"
R9_CHAT_URL = "http://127.0.77.1:7800/v1/chat/completions"
LOG_PATH = Path("/srv/bzrg/pyvd/logs/llm_client.jsonl")

class ReasoningOnlyError(Exception):
    def __init__(self, reasoning_preview: str = ""):
        super().__init__("Model returned reasoning_content without content")
        self.reasoning_preview = reasoning_preview

def _log(level: str, event: str, **fields):
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.now(timezone.utc).isoformat(), "level": level, "event": event, **fields}
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass

def notify_uac(agent: str, title: str, detail: str):
    try:
        data = json.dumps({"agent": agent, "category": "error", "title": title, "detail": detail}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(f"{UAC_URL}/uac/notify", data=data, headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=2).read()
    except Exception:
        pass

def get_vault_secret(key: str) -> str:
    try:
        import importlib.util
        _sp = importlib.util.spec_from_file_location("uac_vault_manager", "/srv/bzrg/teams/atsh/uac/funcs/vault_manager.py")
        _mod = importlib.util.module_from_spec(_sp)
        _sp.loader.exec_module(_mod)
        return _mod.get_pub_secret(key) or ""
    except Exception as e:
        _log("ERROR", "vault_import_failed", key=key, error=str(e))
        return ""

def _get_r9_key() -> str:
    k = get_vault_secret("pub_9router_key")
    if k:
        return k
    try:
        if "/srv/bzrg/teams/atsh/swp" not in sys.path:
            sys.path.insert(0, "/srv/bzrg/teams/atsh/swp")
        from vault import vault_manager as swp_vm
        k2 = swp_vm.get_secret("9router_api_key") or ""
        if k2:
            return k2
    except Exception:
        pass
    cfg_p = Path("/srv/bzrg/teams/baad/forge/config.json")
    if cfg_p.exists():
        try:
            return json.loads(cfg_p.read_text(encoding="utf-8"))["models"]["providers"]["9R"]["api_key"]
        except Exception:
            pass
    return ""

def check_uac_gate(agent: str, target: str) -> dict:
    try:
        payload = json.dumps({"agent": agent, "target": target}).encode("utf-8")
        req = urllib.request.Request(f"{UAC_URL}/uac/gate", data=payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=3) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        _log("ERROR", "uac_gate_unreachable", agent=agent, target=target, error=str(e))
        notify_uac(agent, "UAC Gate Unreachable", str(e))
        return {"allowed": False, "message": "UAC Gate unreachable"}

def parse_sse_or_json(raw_body: str) -> str:
    text = (raw_body or "").strip()
    if not text:
        raise ValueError("Empty response from LLM")
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if "error" in obj:
                raise RuntimeError(str(obj["error"]))
            ch0 = (obj.get("choices") or [{}])[0]
            msg_obj = ch0.get("message") or ch0.get("delta") or {}
            content = (msg_obj.get("content") or "").strip()
            if content:
                return content
            reasoning = (msg_obj.get("reasoning_content") or "").strip()
            if reasoning:
                raise ReasoningOnlyError(reasoning[:300])
            raise ValueError("Empty content in JSON response")
        except json.JSONDecodeError:
            pass

    parts = []
    r_parts = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(":"):
            continue
        if line.startswith("data:"):
            line = line[5:].strip()
        if not line or line == "[DONE]":
            continue
        try:
            chunk = json.loads(line)
            ch0 = (chunk.get("choices") or [{}])[0]
            delta = ch0.get("delta") or {}
            msg = ch0.get("message") or {}
            part = delta.get("content") or msg.get("content") or ""
            if part:
                parts.append(part)
            rpart = delta.get("reasoning_content") or msg.get("reasoning_content") or ""
            if rpart:
                r_parts.append(rpart)
        except json.JSONDecodeError:
            continue
    assembled = "".join(parts).strip()
    if assembled:
        return assembled
    if r_parts:
        raise ReasoningOnlyError("".join(r_parts).strip()[:300])
    raise ValueError(f"Unparseable LLM payload: {text[:160]}")

def chat_completion(agent: str, messages: list, models: list = None, temperature: float = 0.5, timeout: int = 35) -> dict:
    gate = check_uac_gate(agent, "llm:9router")
    if not gate.get("allowed"):
        return {"ok": False, "denied": True, "error": gate.get("message", "دسترسی توسط UAC بسته شده است.")}

    api_key = _get_r9_key()
    if not api_key:
        notify_uac(agent, "Missing 9Router Key", "No 9Router key found in UAC vault")
        return {"ok": False, "error": "کلید 9Router در خزانه تنظیم نشده است."}

    candidates = models or ["oc/deepseek-v4.1-flash-free", "Nvidia"]
    last_err = ""
    saw_reasoning = False
    for mdl in candidates:
        try:
            body = json.dumps({"model": mdl, "messages": messages, "temperature": temperature, "stream": False}, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(R9_CHAT_URL, data=body, headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8")
            reply = parse_sse_or_json(raw)
            usage = {}
            if raw.strip().startswith("{"):
                try:
                    usage = json.loads(raw).get("usage") or {}
                except Exception:
                    usage = {}
            _log("INFO", "llm_ok", agent=agent, model=mdl)
            return {"ok": True, "model": mdl, "reply": reply, "usage": usage}
        except ReasoningOnlyError as re_err:
            saw_reasoning = True
            last_err = str(re_err)
            _log("WARN", "llm_reasoning_only", agent=agent, model=mdl, reasoning_only=True, reasoning_preview=re_err.reasoning_preview)
            time.sleep(0.3)
        except Exception as e:
            last_err = str(e)
            _log("WARN", "llm_fallback", agent=agent, model=mdl, error=last_err)
            time.sleep(0.5)

    if saw_reasoning:
        return {"ok": True, "reply": "پاسخ مدل آماده نشد؛ دوباره تلاش کن یا مدل را عوض کن.", "reasoning_only": True}

    notify_uac(agent, "LLM All Routes Failed", last_err)
    return {"ok": False, "error": f"خطا در ارتباط با مدل: {last_err}"}
