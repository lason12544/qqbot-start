#!/usr/bin/env python
"""TTS voice client for QQbotStart.

Engines:
  edge       Microsoft Edge TTS voices (no model download, many zh/yue/ja/en voices)
  gptsovits  GPT-SoVITS api_v2 (voice cloning from a reference clip, e.g. a game character)

Config lives in QQbotStart/voice-config.json (edited from the dashboard).
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

import requests

import common

CONFIG_FILE = common.QQBOTSTART / "voice-config.json"
REF_DIR = common.QQBOTSTART / "voice-refs"
MODELS_DIR = common.QQBOTSTART / "voice-models"
MAX_CHARS = 220
SOVITS_DIR = Path(r"E:\AItools\GPT-SoVITS")

DEFAULT_CONFIG = {
    "enabled": True,
    "defaultVoice": "hk-female",
    "gptSovitsUrl": "http://127.0.0.1:9880",
    "gptSovitsDir": r"E:\AItools\GPT-SoVITS",
    "fallbackVoice": "cn-female",
    "voices": [
        {"id": "hk-female", "label": "粵語女聲（HiuGaai）", "engine": "edge",
         "edgeVoice": "zh-HK-HiuGaaiNeural", "rate": 0, "pitch": 0},
        {"id": "cn-female", "label": "普通話女聲（Xiaoxiao）", "engine": "edge",
         "edgeVoice": "zh-CN-XiaoxiaoNeural", "rate": 0, "pitch": 0},
        {"id": "jp-female", "label": "日語女聲（Nanami）", "engine": "edge",
         "edgeVoice": "ja-JP-NanamiNeural", "rate": 0, "pitch": 0},
    ],
    # key (group:123 / private:456) -> {"enabled": bool, "voice": id}
    "perConversation": {},
}


def load_config() -> dict:
    try:
        cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}
    out = json.loads(json.dumps(DEFAULT_CONFIG))
    if isinstance(cfg, dict):
        for k in ("enabled", "defaultVoice", "gptSovitsUrl", "gptSovitsDir", "fallbackVoice"):
            if k in cfg:
                out[k] = cfg[k]
        if isinstance(cfg.get("voices"), list) and cfg["voices"]:
            out["voices"] = [v for v in cfg["voices"] if isinstance(v, dict) and v.get("id")]
        if isinstance(cfg.get("perConversation"), dict):
            out["perConversation"] = cfg["perConversation"]
    return out


def _backup_config():
    """聲線設定每次被覆寫前先備份：誤刪（包括程式誤刪）都能找回。"""
    try:
        if not CONFIG_FILE.exists():
            return
        bdir = common.QQBOTSTART / "backups" / "voice-config"
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / time.strftime("voice-config-%Y%m%d-%H%M%S.json")).write_bytes(CONFIG_FILE.read_bytes())
        olds = sorted(bdir.glob("voice-config-*.json"))
        for f in olds[:-20]:
            f.unlink(missing_ok=True)
    except Exception:
        pass


def save_config(cfg: dict):
    _backup_config()
    clean = {
        "enabled": bool(cfg.get("enabled", True)),
        "defaultVoice": str(cfg.get("defaultVoice") or ""),
        "gptSovitsUrl": str(cfg.get("gptSovitsUrl") or "http://127.0.0.1:9880").rstrip("/"),
        "gptSovitsDir": str(cfg.get("gptSovitsDir") or r"E:\AItools\GPT-SoVITS"),
        "fallbackVoice": str(cfg.get("fallbackVoice") or ""),
        "voices": [],
        "perConversation": {},
    }
    for v in cfg.get("voices") or []:
        vid = re.sub(r"[^A-Za-z0-9_\-]", "", str(v.get("id") or ""))[:40]
        if not vid:
            continue
        item = {
            "id": vid,
            "label": str(v.get("label") or vid)[:60],
            "engine": "gptsovits" if v.get("engine") == "gptsovits" else "edge",
            "edgeVoice": str(v.get("edgeVoice") or "zh-HK-HiuGaaiNeural")[:60],
            "rate": max(-50, min(100, int(v.get("rate") or 0))),
            "pitch": max(-50, min(50, int(v.get("pitch") or 0))),
        }
        if item["engine"] == "gptsovits":
            item["refAudio"] = str(v.get("refAudio") or "")[:300]
            item["refText"] = str(v.get("refText") or "")[:300]
            item["refLang"] = str(v.get("refLang") or "zh")[:8]
            mdl = v.get("model")
            if isinstance(mdl, dict) and mdl.get("gpt") and mdl.get("sovits"):
                item["model"] = {k: str(mdl.get(k) or "")[:300] for k in ("gpt", "sovits", "repo", "license")}
            src = v.get("source")
            if isinstance(src, dict):
                item["source"] = {k: str(src.get(k) or "")[:200] for k in ("dataset", "license", "clipId")}
            item["textLang"] = str(v.get("textLang") or "zh")[:8]
        clean["voices"].append(item)
    ids = {v["id"] for v in clean["voices"]}
    if clean["defaultVoice"] not in ids:
        clean["defaultVoice"] = clean["voices"][0]["id"] if clean["voices"] else ""
    for k, v in (cfg.get("perConversation") or {}).items():
        if re.fullmatch(r"(group|private):\d+", str(k)) and isinstance(v, dict):
            clean["perConversation"][k] = {
                "enabled": v.get("enabled") is not False,
                "voice": v.get("voice") if v.get("voice") in ids else "",
            }
    CONFIG_FILE.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    return clean


def match_voice(cfg: dict, wanted: str):
    """Strict lookup by id, exact label, or label/id substring. Returns None when nothing matches."""
    w = str(wanted or "").strip().casefold()
    if not w:
        return None
    voices = cfg.get("voices") or []
    for v in voices:
        if str(v.get("id", "")).casefold() == w or str(v.get("label", "")).casefold() == w:
            return v
    hits = [v for v in voices if w in str(v.get("label", "")).casefold() or w in str(v.get("id", "")).casefold()]
    return hits[0] if len(hits) == 1 else None  # 多於一個就算唔明確，當搵唔到


def find_voice(cfg: dict, wanted: str = "", key: str = ""):
    voices = {v["id"]: v for v in cfg["voices"]}
    wanted = str(wanted or "").strip()
    if wanted:
        if wanted in voices:
            return voices[wanted]
        for v in cfg["voices"]:
            if wanted.casefold() in (v.get("label") or "").casefold():
                return v
    conv = (cfg.get("perConversation") or {}).get(key) or {}
    if conv.get("voice") in voices:
        return voices[conv["voice"]]
    return voices.get(cfg.get("defaultVoice")) or (cfg["voices"][0] if cfg["voices"] else None)


def conversation_enabled(cfg: dict, key: str) -> bool:
    if not cfg.get("enabled", True):
        return False
    conv = (cfg.get("perConversation") or {}).get(key)
    return not (isinstance(conv, dict) and conv.get("enabled") is False)


def clean_text(text: str) -> str:
    t = re.sub(r"https?://\S+", "", str(text or ""))
    t = re.sub(r"\[[^\]]{0,30}\]", "", t)          # [表情] 之類標記
    t = re.sub(r"[\U0001F000-\U0001FFFF\u2600-\u27BF]", "", t)  # emoji
    t = re.sub(r"\s+", " ", t).strip()
    return t[:MAX_CHARS]


async def _edge(text: str, v: dict) -> bytes:
    import edge_tts
    rate = "%+d%%" % int(v.get("rate") or 0)
    pitch = "%+dHz" % int(v.get("pitch") or 0)
    comm = edge_tts.Communicate(text, v.get("edgeVoice") or "zh-HK-HiuGaaiNeural", rate=rate, pitch=pitch)
    chunks = []
    async for ch in comm.stream():
        if ch["type"] == "audio":
            chunks.append(ch["data"])
    data = b"".join(chunks)
    if not data:
        raise RuntimeError("Edge-TTS 沒有回傳音頻")
    return data


def sovits_up(base: str) -> bool:
    try:
        requests.get(base + "/docs", timeout=3)
        return True
    except Exception:
        return False


def _forget_loaded():
    _LOADED["gpt"] = None
    _LOADED["sovits"] = None


def start_sovits(cfg: dict, wait=150) -> bool:
    """Start GPT-SoVITS api_v2.py hidden if not running. Returns True when reachable."""
    import subprocess
    base = (cfg.get("gptSovitsUrl") or "http://127.0.0.1:9880").rstrip("/")
    if sovits_up(base):
        return True
    _forget_loaded()  # 進程重啟：之前載入的權重已不存在
    root = Path(cfg.get("gptSovitsDir") or SOVITS_DIR)
    py = root / "runtime" / "python.exe"
    if not (py.exists() and (root / "api_v2.py").exists()):
        return False
    port = base.rsplit(":", 1)[-1]
    log = open(root / "api_v2.log", "ab")
    subprocess.Popen([str(py), "api_v2.py", "-a", "127.0.0.1", "-p", port, "-c", "GPT_SoVITS/configs/tts_infer.yaml"],
                     cwd=str(root), stdout=log, stderr=log,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    end = time.time() + wait
    while time.time() < end:
        time.sleep(2)
        if sovits_up(base):
            return True
    return False


_LOADED = {"gpt": None, "sovits": None}
_WEIGHT_LOCK = __import__("threading").Lock()
DEFAULT_WEIGHTS = {
    "gpt": "GPT_SoVITS/pretrained_models/s1v3.ckpt",
    "sovits": "GPT_SoVITS/pretrained_models/v2Pro/s2Gv2ProPlus.pth",
}


def _weights_path(name: str, cfg: dict) -> str:
    """Relative names live in voice-models/; api_v2 needs a path it can open, so return an absolute one."""
    if not name:
        return ""
    if name.startswith("GPT_SoVITS/"):
        return name
    p = Path(name)
    if not p.is_absolute():
        p = MODELS_DIR / name
    if not p.exists():
        raise RuntimeError("找不到模型檔：" + str(p.name))
    return str(p)


def ensure_weights(v: dict, base: str, cfg: dict):
    """Switch GPT-SoVITS to this voice's own model (or back to the default) only when it differs from what is loaded."""
    mdl = v.get("model") if isinstance(v.get("model"), dict) else None
    want_gpt = _weights_path(mdl["gpt"], cfg) if mdl else DEFAULT_WEIGHTS["gpt"]
    want_sov = _weights_path(mdl["sovits"], cfg) if mdl else DEFAULT_WEIGHTS["sovits"]
    with _WEIGHT_LOCK:
        for kind, want, ep in (("gpt", want_gpt, "/set_gpt_weights"), ("sovits", want_sov, "/set_sovits_weights")):
            if _LOADED[kind] == want:
                continue
            try:
                r = requests.get(base + ep, params={"weights_path": want}, timeout=180)
            except Exception as exc:
                raise RuntimeError("切換模型失敗（連唔到 GPT-SoVITS）：" + str(exc)[:100])
            if r.status_code != 200:
                _LOADED[kind] = None
                raise RuntimeError("切換模型失敗（%s）：%s" % (kind, r.text[:160]))
            _LOADED[kind] = want


def _sovits(text: str, v: dict, base: str) -> bytes:
    ref = str(v.get("refAudio") or "")
    if ref and not Path(ref).is_absolute():
        ref = str(REF_DIR / ref)
    if not ref or not Path(ref).exists():
        raise RuntimeError("GPT-SoVITS 聲線缺少參考音檔")
    ensure_weights(v, base, {})
    payload = {
        "text": text, "text_lang": v.get("textLang") or "zh",
        "ref_audio_path": ref, "prompt_text": v.get("refText") or "",
        "prompt_lang": v.get("refLang") or "zh", "media_type": "wav", "streaming_mode": False,
    }
    try:
        r = requests.post(base + "/tts", json=payload, timeout=120)
    except Exception as exc:
        raise RuntimeError("連唔到 GPT-SoVITS（%s）：%s" % (base, str(exc)[:120]))
    if r.status_code != 200:
        raise RuntimeError("GPT-SoVITS 錯誤：" + r.text[:200])
    return r.content


def synth(text: str, voice: dict, cfg: dict) -> tuple[bytes, str]:
    """Blocking. Returns (audio bytes, extension). Falls back to an Edge voice when GPT-SoVITS fails."""
    text = clean_text(text)
    if not text:
        raise RuntimeError("冇可讀嘅文字")
    if voice.get("engine") == "gptsovits":
        base = (cfg.get("gptSovitsUrl") or "http://127.0.0.1:9880").rstrip("/")
        try:
            if not sovits_up(base):
                start_sovits(cfg)
            return _sovits(text, voice, base), "wav"
        except Exception:
            fb = next((x for x in cfg.get("voices") or [] if x.get("id") == cfg.get("fallbackVoice")
                       and x.get("engine") == "edge"), None)
            if not fb:
                raise
            return asyncio.run(_edge(text, fb)), "mp3"
    return asyncio.run(_edge(text, voice)), "mp3"


def list_edge_voices():
    import edge_tts
    vs = asyncio.run(edge_tts.list_voices())
    keep = ("zh-", "ja-JP", "en-US", "en-GB", "ko-KR")
    return [{"name": v["ShortName"], "gender": v["Gender"], "locale": v["Locale"]}
            for v in vs if v["Locale"].startswith(keep)]


def cleanup(dir_: Path, max_age=1800):
    now = time.time()
    for p in dir_.glob("*"):
        try:
            if p.is_file() and now - p.stat().st_mtime > max_age:
                p.unlink()
        except Exception:
            pass
