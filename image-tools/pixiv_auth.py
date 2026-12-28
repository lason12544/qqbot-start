#!/usr/bin/env python
"""Local Pixiv login helper (PKCE, browser login -> refresh token).

The user logs in on pixiv.net in their own browser. The password never goes
through this program, the model, the dashboard log, or QQ. Only the one-time
"code" from the redirected URL is passed back, exchanged here for a refresh
token, and stored locally in QQbridge/state/media-secrets.json (which is never
returned by any model-facing API).

CLI:
  pixiv_auth.py start
  pixiv_auth.py complete '<json with codeOrUrl>'
  pixiv_auth.py status
  pixiv_auth.py verify
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import sys
import time
from urllib.parse import parse_qs, unquote, urlencode, urlparse

import requests

HERE = __import__("pathlib").Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

USER_AGENT = "PixivAndroidApp/5.0.234 (Android 11; Pixel 5)"
REDIRECT_URI = "https://app-api.pixiv.net/web/v1/users/auth/pixiv/callback"
LOGIN_URL = "https://app-api.pixiv.net/web/v1/login"
AUTH_TOKEN_URL = "https://oauth.secure.pixiv.net/auth/token"
CLIENT_ID = "MOBrBDS8blbauoSck0ZfDbtuzpyT"
CLIENT_SECRET = "lsACyCD94FhDUtGTXi3QzcFE2uU1hqtDaKeqrdwj"
PENDING = "pixiv-login-pending.json"


def _out(obj):
    print(json.dumps(obj, ensure_ascii=False))


def _pending_path():
    return common.state_dir() / PENDING


def _s256(data: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")


def _extract_code(text: str) -> str:
    text = str(text or "").strip().strip('\'"').strip()
    if not text:
        return ""
    m = re.search(r"[?&]code=([^&#\s]+)", text)
    if m:
        return unquote(m.group(1)).strip()
    if text.startswith("http") or "://" in text:
        try:
            q = parse_qs(urlparse(text).query)
            if q.get("code"):
                return str(q["code"][0]).strip()
        except Exception:
            pass
    # 允许直接贴 code 本身（一般约 30+ 字）
    if re.fullmatch(r"[A-Za-z0-9._~-]{10,200}", text):
        return text
    return ""


def cmd_start():
    verifier = secrets.token_urlsafe(32)
    challenge = _s256(verifier.encode("ascii"))
    path = _pending_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"codeVerifier": verifier, "createdAt": int(time.time())}, ensure_ascii=False), encoding="utf-8")
    url = f"{LOGIN_URL}?" + urlencode({
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "client": "pixiv-android",
    })
    _out({"ok": True, "loginUrl": url, "expiresAt": int(time.time()) + 600,
          "hint": "喺新分頁登入 Pixiv；完成後網址會變成 pixiv://account/login?code=...，複製成個網址貼返控制台。"})


def cmd_complete(payload: str):
    try:
        body = json.loads(payload or "{}")
    except Exception:
        body = {}
    code = _extract_code(body.get("codeOrUrl") or body.get("url") or body.get("code") or "")
    if not code:
        _out({"ok": False, "error": "搵唔到 code：請貼完成登入後嘅完整網址（pixiv://account/login?code=...）或者個 code 本身。"})
        return
    try:
        pending = json.loads(_pending_path().read_text(encoding="utf-8"))
        verifier = pending.get("codeVerifier") or ""
    except Exception:
        verifier = ""
    if not verifier:
        _out({"ok": False, "error": "未開始登入流程（或已過期）。請先按「開始 Pixiv 登入」再貼 code。"})
        return
    try:
        r = requests.post(
            AUTH_TOKEN_URL,
            data={
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
                "code": code,
                "code_verifier": verifier,
                "grant_type": "authorization_code",
                "include_policy": "true",
                "redirect_uri": REDIRECT_URI,
            },
            headers={"User-Agent": USER_AGENT},
            timeout=30,
        )
    except Exception as exc:
        _out({"ok": False, "error": "連唔到 Pixiv token endpoint：" + type(exc).__name__})
        return
    try:
        data = r.json()
    except Exception:
        data = {}
    if r.status_code != 200 or not data.get("refresh_token"):
        desc = data.get("error_description") or data.get("message") or data.get("error") or ("HTTP " + str(r.status_code))
        _out({"ok": False, "error": "Pixiv 拒絕登入：" + str(desc)[:300]})
        return
    user = data.get("user") or {}
    secrets_obj = common.read_secrets()
    secrets_obj["pixiv"] = {
        "refreshToken": data.get("refresh_token"),
        "userId": str(user.get("id") or user.get("user_id") or ""),
        "name": str(user.get("name") or ""),
        "updatedAt": int(time.time()),
    }
    common.save_secrets(secrets_obj)
    try:
        _pending_path().unlink(missing_ok=True)
    except Exception:
        pass
    _out({"ok": True, "userId": str(user.get("id") or ""), "name": str(user.get("name") or "")})


def cmd_status():
    sec = common.read_secrets().get("pixiv") or {}
    _out({"ok": True, "loggedIn": bool(sec.get("refreshToken")), "userId": sec.get("userId") or "",
          "name": sec.get("name") or "", "updatedAt": sec.get("updatedAt") or 0})


def cmd_verify():
    sec = common.read_secrets().get("pixiv") or {}
    token = sec.get("refreshToken")
    if not token:
        _out({"ok": False, "loggedIn": False, "error": "尚未登入 Pixiv"})
        return
    try:
        import pixiv_client
        info = pixiv_client.verify_token(token)
        _out({"ok": True, "loggedIn": True, **info})
    except Exception as exc:
        _out({"ok": False, "loggedIn": False, "error": str(exc)[:300]})


def main():
    args = sys.argv[1:]
    cmd = args[0] if args else "status"
    if cmd == "start":
        cmd_start()
    elif cmd == "complete":
        cmd_complete(args[1] if len(args) > 1 else "{}")
    elif cmd == "status":
        cmd_status()
    elif cmd == "verify":
        cmd_verify()
    else:
        _out({"ok": False, "error": "unknown command: " + cmd})


if __name__ == "__main__":
    main()
