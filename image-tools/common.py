"""Shared local paths / config helpers for qq-media MCP and Pixiv login helper."""
from __future__ import annotations

import hmac
import json
import os
import re
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
QQBOTSTART = HERE.parent


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def load_settings():
    return _read_json(QQBOTSTART / "settings.json", {}) or {}


def bridge_dir() -> Path:
    raw = load_settings().get("bridgeDir") or r"D:\QQbot\QQbridge"
    return Path(raw)


def state_dir() -> Path:
    return bridge_dir() / "state"


def bridge_config():
    return _read_json(bridge_dir() / "config.json", {}) or {}


def console_token() -> str:
    try:
        return (state_dir() / "console-token").read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def bridge_base() -> str:
    cfg = bridge_config()
    port = cfg.get("consolePort") or 3100
    return f"http://127.0.0.1:{int(port)}"


def policy_file() -> Path:
    return state_dir() / "media-policy.json"


def secrets_file() -> Path:
    return state_dir() / "media-secrets.json"


def read_policy():
    raw = _read_json(policy_file(), {}) or {}
    groups = raw.get("groups") or {}
    raw_privates = raw.get("privates") or {}
    out = {}
    for gid, val in groups.items():
        out[str(gid)] = {"r17": bool((val or {}).get("r17")), "r18": bool((val or {}).get("r18"))}
    privates = {}
    for uid, val in raw_privates.items():
        privates[str(uid)] = {"r17": bool((val or {}).get("r17")), "r18": bool((val or {}).get("r18"))}
    return {"groups": out, "privates": privates, "r18Forward": raw.get("r18Forward", True) is not False}


def write_policy(policy):
    _write_json(policy_file(), {
        "groups": policy.get("groups") or {},
        "privates": policy.get("privates") or {},
        "r18Forward": policy.get("r18Forward", True) is not False,
        "updatedAt": int(time.time()),
    })


def read_secrets():
    return _read_json(secrets_file(), {}) or {}


def save_secrets(secrets):
    _write_json(secrets_file(), secrets or {})


def mask_secret(value: str) -> str:
    s = str(value or "")
    if not s:
        return ""
    if len(s) <= 8:
        return "•" * len(s)
    return s[:2] + "…" + s[-4:]


def canonical_key(key: str):
    """Return canonical 'group:123' / 'private:123' or ''. Read open group for details."""
    m = re.fullmatch(r"\s*(group|private)\s*:\s*0*(\d{1,20})\s*", str(key or ""))
    if not m:
        return ""
    return f"{m.group(1)}:{int(m.group(2))}"


def verify_agent_token(key: str, token: str) -> bool:
    """Same check as bridge agentTokenOk(): compare with social-v2 state for the session."""
    k = canonical_key(key)
    if not k or not token:
        return False
    state = _read_json(state_dir() / "social-v2.json", {}) or {}
    conv = (state.get("conversations") or {}).get(k) or {}
    stored = conv.get("agentToken") or ""
    return bool(stored) and hmac.compare_digest(str(stored), str(token))


def group_id_from_key(key: str):
    k = canonical_key(key)
    if not k or not k.startswith("group:"):
        return None
    return k.split(":", 1)[1]
