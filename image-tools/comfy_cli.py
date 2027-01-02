#!/usr/bin/env python
"""CLI for the dashboard: comfy_cli.py status | start | stop | draw <request.json>

draw: request.json = {prompt, mode, rating, aspect, refs:[path...], pixivId, pixivQuery}
Prints one JSON line (last line of stdout).  draw returns {"ok":true,"image":"<path>","info":{}}.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import comfy_client  # noqa: E402


def out(o):
    print(json.dumps(o, ensure_ascii=False))


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    try:
        if cmd == "status":
            up = comfy_client.is_up()
            out({"ok": True, "up": up, "queue": comfy_client.queue_info() if up else None,
                 "dir": comfy_client.settings()["dir"], "url": comfy_client.settings()["url"]})
        elif cmd == "start":
            started = comfy_client.ensure_running()
            out({"ok": True, "up": True, "started": started})
        elif cmd == "stop":
            out({"ok": True, "killed": comfy_client.stop_comfy()})
        elif cmd == "jobs":
            up = comfy_client.is_up()
            out({"ok": True, "up": up, "queue": comfy_client.queue_info() if up else None,
                 "jobs": comfy_client.list_jobs(15)})
        elif cmd == "draw":
            req = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            prompt = str(req.get("prompt") or "").strip()
            if len(prompt) < 3:
                raise RuntimeError("prompt 太短")
            hits = comfy_client.blocked_words(prompt + " " + str(req.get("pixivQuery") or ""))
            if hits:
                raise RuntimeError("內容含未成年／學生相關字眼（%s），已拒絕" % "、".join(hits))
            job_id = "web-" + uuid.uuid4().hex[:6]
            rating = str(req.get("rating") or "r17")
            comfy_client.record_job(job_id, state="fetching", source="web", key="控制台",
                                    mode=req.get("mode") or "auto", rating=rating, prompt=prompt[:200])
            try:
                refs = [Path(p).read_bytes() for p in (req.get("refs") or [])][:4]
                labels = [""] * len(refs)
                links, notes = [], ["人設圖"] * len(refs)
                pids = [x for x in re.split(r"[\s,，、|]+", str(req.get("pixivId") or "")) if x]
                queries = []
                if req.get("pixivQuery"):
                    import server as media_server  # heavy import only when needed
                    queries = media_server._split_queries(req.get("pixivQuery"))
                if pids or queries:
                    import server as media_server
                    used = []
                    for kind, val in [("id", x) for x in pids] + [("q", x) for x in queries]:
                        if len(refs) >= 4:
                            break
                        data, link, cand = asyncio.run(media_server._comfy_pixiv_ref(
                            val if kind == "id" else "", val if kind == "q" else "", rating, used))
                        used.append(str(cand.get("id")))
                        refs.append(data)
                        labels.append(val if kind == "q" else "")
                        links.append(link)
                        notes.append("Pixiv《%s》" % (cand.get("title") or "?")[:30])
                comfy_client.record_job(job_id, state="running", refs=notes, links=links, started=time.time())
                data, info = comfy_client.generate(prompt, refs, req.get("mode") or "auto",
                                                   rating, req.get("aspect") or "3:4", None, 300, labels)
                comfy_client.record_job(job_id, state="done", info=info)
            except Exception as exc:
                comfy_client.record_job(job_id, state="failed", error=str(exc)[:300])
                raise
            res_dir = Path(tempfile.gettempdir()) / "qqbot-comfy-results"
            res_dir.mkdir(exist_ok=True)
            for old in res_dir.glob("*.jpg"):
                if time.time() - old.stat().st_mtime > 3600:
                    old.unlink(missing_ok=True)
            p = res_dir / ("r%d.jpg" % int(time.time() * 1000))
            p.write_bytes(data)
            info["pixivLink"] = " ".join(links)
            info["refNotes"] = notes
            out({"ok": True, "image": str(p), "info": info})
        else:
            out({"ok": False, "error": "unknown command"})
    except Exception as exc:
        out({"ok": False, "error": str(exc)[:400]})


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    main()
