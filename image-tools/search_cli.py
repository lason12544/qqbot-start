#!/usr/bin/env python
"""CLI for dashboard image-search test: search_cli.py <local_image_path | http_url>

Prints one JSON line: {"ok": true, "text": "..."} or {"ok": false, "error": "..."}.
"""
from __future__ import annotations

import asyncio
import json
import mimetypes
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import server  # noqa: E402


def _out(obj):
    print(json.dumps(obj, ensure_ascii=False))


async def main():
    raw = sys.argv[1].strip() if len(sys.argv) > 1 else ""
    if not raw:
        _out({"ok": False, "error": "no input"})
        return
    try:
        if raw.startswith("http://") or raw.startswith("https://"):
            image, mime, how = await server._image_bytes_for("", "", "", raw)
        else:
            p = Path(raw)
            image = p.read_bytes()
            mime = mimetypes.guess_type(p.name)[0] or "image/jpeg"
            how = "uploaded"
            if len(image) > 10 * 1024 * 1024:
                raise RuntimeError("圖太大（>10MB）")
        if not str(mime).startswith("image/"):
            mime = "image/jpeg"
        text = await server.search_image_core(image, mime, how)
        _out({"ok": True, "text": text})
    except Exception as exc:
        _out({"ok": False, "error": str(exc)[:400]})


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    asyncio.run(main())
