#!/usr/bin/env python
"""One-shot query helper for the QQBotStart dashboard's mai-web tester.

Usage: query.py '{"game":"原神","query":"芙寧娜","focus":"元素爆發","limit":6000}'
       query.py '{"url":"https://promilia.wiki/hero/101003","focus":"技能"}'
Prints a single JSON object: {"success": bool, "text": "..."} (Traditional Chinese).
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

# The dashboard's Node child reads stdout as UTF-8; Windows Python defaults to
# the ANSI code page when stdout is a pipe. Force UTF-8 here.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import server  # noqa: E402  (the MCP adapter, reused without starting MCP transport)


async def main():
    raw = sys.argv[1] if len(sys.argv) > 1 else (sys.stdin.read() or "{}")
    try:
        req = json.loads(raw)
    except Exception:
        req = {}
    if not isinstance(req, dict):
        req = {}
    try:
        try:
            limit = int(req.get("limit") or 6000)
        except Exception:
            limit = 6000
        limit = max(400, min(limit, 30000))
        url = str(req.get("url") or "").strip()
        g, q, f = server._split_args(str(req.get("game") or ""), str(req.get("query") or ""), str(req.get("focus") or ""))
        app = await server._get_plugin()
        if not url and q.strip().lower().startswith(("http://", "https://")):
            url = q.strip()
        if url:
            result = await app.lookup("", url, server.mai_plugin.to_simp(f), limit=limit)
        else:
            result = await app.lookup(
                server.mai_plugin.to_simp(g),
                server.mai_plugin.to_simp(q),
                server.mai_plugin.to_simp(f),
                limit=limit,
            )
        print(json.dumps({"success": bool(result.get("success")), "text": server._as_text(result)}, ensure_ascii=False))
    except Exception as exc:  # always answer JSON so the dashboard can show the error
        text = "查詢失敗：" + type(exc).__name__ + "：" + str(exc)[:200]
        try:
            text = server.mai_plugin.to_trad(text)
        except Exception:
            pass
        print(json.dumps({"success": False, "text": text}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
