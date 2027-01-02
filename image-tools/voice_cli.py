#!/usr/bin/env python
"""Dashboard CLI: voice_cli.py edge-voices | test <request.json>

test request: {text, voice (full voice object), gptSovitsUrl}. Prints JSON; test returns {"ok":true,"file":path,"ext":"mp3"}.
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import voice_client  # noqa: E402


def out(o):
    print(json.dumps(o, ensure_ascii=False))


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        if cmd == "edge-voices":
            out({"ok": True, "voices": voice_client.list_edge_voices()})
        elif cmd == "sovits-status":
            c = voice_client.load_config()
            out({"ok": True, "up": voice_client.sovits_up(c["gptSovitsUrl"]), "dir": c["gptSovitsDir"]})
        elif cmd == "sovits-start":
            out({"ok": True, "up": voice_client.start_sovits(voice_client.load_config())})
        elif cmd == "sovits-stop":
            import subprocess
            port = voice_client.load_config()["gptSovitsUrl"].rsplit(":", 1)[-1].strip("/")
            o = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True).stdout
            pids = {l.split()[-1] for l in o.splitlines() if "LISTENING" in l and (":%s " % port) in l}
            for pid in pids:
                subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True)
            out({"ok": True, "killed": sorted(pids)})
        elif cmd == "model-search":
            import voice_models
            req = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            out({"ok": True, "results": voice_models.search(req.get("query") or "")})
        elif cmd == "model-inspect":
            import voice_models
            req = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            out({"ok": True, **voice_models.inspect(req["repo"])})
        elif cmd == "model-install":
            import voice_models
            req = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            out({"ok": True, **voice_models.install(req["repo"], req.get("label") or "", req.get("lang") or "zh", req.get("ref"),
                                                    req.get("gpt") or "", req.get("sovits") or "")})
        elif cmd == "hunt-search":
            import voice_hunt
            req = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            out({"ok": True, "results": voice_hunt.search(req.get("query") or "")})
        elif cmd == "hunt-clips":
            import voice_hunt
            req = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            out({"ok": True, **voice_hunt.clips(req["dataset"], req.get("config") or "", req.get("split") or "train", int(req.get("want") or 8), req.get("character") or "", req.get("lang") or "")})
        elif cmd == "hunt-preview":
            import base64
            import voice_hunt
            req = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            data, mime = voice_hunt.preview(req["src"])
            out({"ok": True, "audioBase64": base64.b64encode(data).decode("ascii"), "mime": mime})
        elif cmd == "hunt-build":
            import voice_hunt
            req = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            out({"ok": True, **voice_hunt.build(req["dataset"], req.get("label") or "", req["clip"], req.get("lang") or "zh", req.get("license") or "")})
        elif cmd == "config":
            out({"ok": True, "config": voice_client.load_config()})
        elif cmd == "save":
            req = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            out({"ok": True, "config": voice_client.save_config(req)})
        elif cmd == "test":
            req = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            cfg = voice_client.load_config()
            if req.get("gptSovitsUrl"):
                cfg["gptSovitsUrl"] = req["gptSovitsUrl"]
            data, ext = voice_client.synth(req.get("text") or "你好，我係小愛。", req.get("voice") or {}, cfg)
            d = Path(tempfile.gettempdir()) / "qqbot-voice-test"
            d.mkdir(exist_ok=True)
            voice_client.cleanup(d, 600)
            p = d / ("v%d.%s" % (int(time.time() * 1000), ext))
            p.write_bytes(data)
            out({"ok": True, "file": str(p), "ext": ext})
        else:
            out({"ok": False, "error": "unknown command"})
    except Exception as exc:
        out({"ok": False, "error": str(exc)[:300]})


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    main()
