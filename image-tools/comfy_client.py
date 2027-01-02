#!/usr/bin/env python
"""ComfyUI client for QQbotStart (local ComfyUI portable, API graphs built in code).

Modes:
  qwen_edit  Qwen-Image 2.1 Turbo edit: 1-4 reference images + prompt (SFW / suggestive)
  sdxl       WAI-NSFW-Illustrious (+ optional IP-Adapter from a reference image), adults only
  z_image    Z-Image-Turbo text-to-image
"""
from __future__ import annotations

import io
import json
import random
import subprocess
import sys
import time
import uuid
from pathlib import Path

import requests
from PIL import Image

import common

ASPECTS = {
    "1:1": (1024, 1024), "3:4": (896, 1152), "4:3": (1152, 896),
    "9:16": (768, 1344), "16:9": (1344, 768),
}
SDXL_NEG = ("lowres, bad anatomy, bad hands, text, error, missing fingers, extra digit, fewer digits, "
            "cropped, worst quality, low quality, jpeg artifacts, signature, watermark, username, blurry, "
            "child, loli, shota, young, underage")
QWEN_SIGMAS = "1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0"
MODES = ("qwen_edit", "sdxl", "z_image")


def settings():
    s = common.load_settings()
    return {
        "dir": str(s.get("comfyDir") or r"E:\AItools\comfyui"),
        "url": str(s.get("comfyUrl") or "http://127.0.0.1:8188").rstrip("/"),
        "autostart": s.get("comfyAutoStart", True) is not False,
    }


def is_up(timeout=3) -> bool:
    try:
        return requests.get(settings()["url"] + "/system_stats", timeout=timeout).status_code == 200
    except Exception:
        return False


def start_comfy():
    cfg = settings()
    root = Path(cfg["dir"])
    py = root / "python_embeded" / "python.exe"
    if not py.exists():
        raise RuntimeError("找不到 ComfyUI：" + str(py))
    port = cfg["url"].rsplit(":", 1)[-1].strip("/") or "8188"
    logs = root / "logs"
    logs.mkdir(exist_ok=True)
    out = open(logs / "comfyui.out.log", "ab")
    err = open(logs / "comfyui.err.log", "ab")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen([str(py), "-s", "ComfyUI\\main.py", "--windows-standalone-build",
                      "--listen", "127.0.0.1", "--port", port],
                     cwd=str(root), stdout=out, stderr=err, creationflags=flags)


def ensure_running(wait=120):
    if is_up():
        return False
    if not settings()["autostart"]:
        raise RuntimeError("ComfyUI 未啟動（已關閉自動啟動）")
    start_comfy()
    end = time.time() + wait
    while time.time() < end:
        time.sleep(2)
        if is_up():
            return True
    raise RuntimeError("ComfyUI 啟動逾時")


def stop_comfy():
    """Kill whatever listens on the ComfyUI port."""
    port = settings()["url"].rsplit(":", 1)[-1].strip("/")
    out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True).stdout
    pids = set()
    for line in out.splitlines():
        if "LISTENING" in line and (":%s " % port) in line:
            pids.add(line.split()[-1])
    for pid in pids:
        subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True)
    return sorted(pids)


def queue_info():
    try:
        q = requests.get(settings()["url"] + "/queue", timeout=5).json()
        return {"running": len(q.get("queue_running") or []), "pending": len(q.get("queue_pending") or [])}
    except Exception:
        return {"running": 0, "pending": 0}


def upload(data: bytes, name: str = "") -> str:
    name = name or ("qq_%s.png" % uuid.uuid4().hex[:12])
    img = Image.open(io.BytesIO(data))
    img.load()
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    if max(img.size) > 2048:
        r = 2048 / max(img.size)
        img = img.resize((int(img.width * r), int(img.height * r)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    r = requests.post(settings()["url"] + "/upload/image",
                      files={"image": (name, buf.getvalue(), "image/png")},
                      data={"overwrite": "true"}, timeout=60)
    r.raise_for_status()
    return r.json()["name"]


def _qwen_graph(prompt, refs, w, h, seed):
    g = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "qwen_image_2.1_turbo_int8_convrot.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_8b_int8_convrot.safetensors", "type": "qwen_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_2.1_vae_bf16.safetensors"}},
        "5": {"class_type": "QwenImage21Cache", "inputs": {"model": ["1", 0], "device": "cpu", "dtype": "int8"}},
        "6": {"class_type": "TextEncodeQwenImage21", "inputs": {
            "clip": ["2", 0], "vae": ["3", 0], "prompt": prompt, "negative_prompt": "", "resolution": 1024}},
        "7": {"class_type": "CFGGuider", "inputs": {"model": ["5", 0], "positive": ["6", 0], "negative": ["6", 1], "cfg": 1}},
        "8": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "9": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "10": {"class_type": "ManualSigmas", "inputs": {"sigmas": QWEN_SIGMAS}},
        "empty": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "11": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["8", 0], "guider": ["7", 0], "sampler": ["9", 0], "sigmas": ["10", 0], "latent_image": ["empty", 0]}},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["3", 0]}},
        "13": {"class_type": "SaveImage", "inputs": {"images": ["12", 0], "filename_prefix": "qqbot-qwen"}},
    }
    for i, name in enumerate(refs[:4], 1):
        g["load%d" % i] = {"class_type": "LoadImage", "inputs": {"image": name}}
        g["6"]["inputs"]["images.image_%d" % i] = ["load%d" % i, 0]
    return g


def _sdxl_graph(prompt, refs, w, h, seed, weight=0.45):
    g = {
        "15": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "waiNSFWIllustrious_v14.safetensors"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "masterpiece, best quality, amazing quality, " + prompt, "clip": ["15", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": SDXL_NEG, "clip": ["15", 1]}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["15", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "qqbot-sdxl"}},
    }
    model = ["15", 0]
    # IP-Adapter 只用單張參考：PLUS 預設 + 0.7 linear 全程套用會令顏色過曝／爆色，
    # 所以降到 0.45、ease out、只作用前 80% 步數，cfg 6→5。
    # 多張參考（多角色）時唔用 IP-Adapter：佢會將幾張圖混成一個人，改靠 prompt 嘅角色 tag。
    if len(refs) == 1:
        g["200"] = {"class_type": "LoadImage", "inputs": {"image": refs[0]}}
        g["201"] = {"class_type": "IPAdapterUnifiedLoader", "inputs": {"model": ["15", 0], "preset": "PLUS (high strength)"}}
        g["202"] = {"class_type": "IPAdapterAdvanced", "inputs": {
            "model": ["201", 0], "ipadapter": ["201", 1], "image": ["200", 0], "weight": weight,
            "weight_type": "ease out", "combine_embeds": "concat", "start_at": 0.0, "end_at": 0.8,
            "embeds_scaling": "V only"}}
        model = ["202", 0]
    g["5"] = {"class_type": "KSampler", "inputs": {
        "model": model, "seed": seed, "steps": 28, "cfg": 5, "sampler_name": "euler_ancestral",
        "scheduler": "normal", "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0], "denoise": 1}}
    return g


def _z_graph(prompt, w, h, seed):
    return {
        "28": {"class_type": "UNETLoader", "inputs": {"unet_name": "z_image_turbo_int8_convrot.safetensors", "weight_dtype": "default"}},
        "30": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_3_4b_fp8_mixed.safetensors", "type": "lumina2", "device": "default"}},
        "29": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
        "27": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["30", 0]}},
        "33": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["27", 0]}},
        "13": {"class_type": "EmptySD3LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "11": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["28", 0], "shift": 3}},
        "3": {"class_type": "KSampler", "inputs": {
            "model": ["11", 0], "seed": seed, "steps": 8, "cfg": 1, "sampler_name": "res_multistep",
            "scheduler": "simple", "positive": ["27", 0], "negative": ["33", 0], "latent_image": ["13", 0], "denoise": 1}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["29", 0]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": "qqbot-z"}},
    }


def pick_mode(mode: str, has_refs: bool, rating: str) -> str:
    mode = (mode or "auto").lower().replace("-", "_")
    if mode in MODES:
        return mode
    if rating == "r18":
        return "sdxl"
    return "qwen_edit" if has_refs else "z_image"


def to_jpeg(data: bytes, max_bytes=1_800_000) -> bytes:
    img = Image.open(io.BytesIO(data)).convert("RGB")
    for q in (92, 86, 80, 74, 68, 60):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q, optimize=True)
        if buf.tell() <= max_bytes:
            return buf.getvalue()
    return buf.getvalue()


def generate(prompt: str, refs_bytes=None, mode="auto", rating="r17", aspect="3:4",
             seed=None, timeout=300, ref_labels=None):
    """Blocking. Returns (jpeg_bytes, info dict). Raises RuntimeError on failure."""
    refs_bytes = list(refs_bytes or [])[:4]
    mode = pick_mode(mode, bool(refs_bytes), rating)
    if mode == "qwen_edit" and not refs_bytes:
        mode = "z_image"
    w, h = ASPECTS.get(aspect, ASPECTS["3:4"])
    seed = int(seed) if seed else random.randint(1, 2**31 - 1)
    started_comfy = ensure_running()
    names = [upload(b) for b in refs_bytes]
    prompt = str(prompt or "").strip()
    if mode == "qwen_edit":
        labels = list(ref_labels or [])
        if len(names) == 1:
            full = ("Use <image1> as the character reference, keep the character design "
                    "(hair, eyes, outfit, face). ") + prompt
        elif names:
            parts = []
            for i in range(len(names)):
                who = labels[i] if i < len(labels) and labels[i] else "character %d" % (i + 1)
                parts.append("<image%d> is %s" % (i + 1, who))
            full = ("; ".join(parts) + ". Draw exactly %d different characters together in one picture, "
                    "each one keeps ONLY the hair, eyes, face and outfit from her own reference image and does not copy clothes from the other references; "
                    "do not merge them and do not add extra people. " % len(names)) + prompt
        else:
            full = prompt
        graph = _qwen_graph(full, names, w, h, seed)
    elif mode == "sdxl":
        graph = _sdxl_graph(prompt, names, w, h, seed)
    else:
        graph = _z_graph(prompt, w, h, seed)
    base = settings()["url"]
    r = requests.post(base + "/prompt", json={"prompt": graph, "client_id": uuid.uuid4().hex}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError("ComfyUI 拒絕工作流：" + r.text[:400])
    pid = r.json()["prompt_id"]
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(1.5)
        hist = requests.get("%s/history/%s" % (base, pid), timeout=15).json()
        item = hist.get(pid)
        if not item:
            continue
        st = item.get("status") or {}
        if st.get("status_str") == "error":
            msgs = [m for m in (st.get("messages") or []) if m and m[0] == "execution_error"]
            detail = (msgs[0][1].get("exception_message") if msgs else "") or "執行錯誤"
            raise RuntimeError("ComfyUI 生成失敗：" + str(detail)[:300])
        for out in (item.get("outputs") or {}).values():
            for im in out.get("images") or []:
                v = requests.get(base + "/view", params={
                    "filename": im["filename"], "subfolder": im.get("subfolder", ""), "type": im.get("type", "output")},
                    timeout=60)
                v.raise_for_status()
                return to_jpeg(v.content), {"mode": mode, "seed": seed, "seconds": round(time.time() - t0, 1),
                                            "size": "%dx%d" % (w, h), "refs": len(names),
                                            "started_comfy": started_comfy,
                                            "ipadapter": mode == "sdxl" and len(names) == 1}
    raise RuntimeError("生成逾時（>%ds）" % timeout)


# ─────────────── 畫圖工作清單（QQ 工具同控制台共用，畀網站顯示排隊） ───────────────

JOBS_FILE = common.QQBOTSTART / "comfy-jobs.json"
MAX_JOBS_KEPT = 40


def _read_jobs():
    try:
        data = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def record_job(job_id: str, **fields):
    """Insert or update a job row. Stale running/queued rows (>15 min) are marked lost."""
    jobs = _read_jobs()
    now = time.time()
    row = next((j for j in jobs if j.get("id") == job_id), None)
    if row is None:
        row = {"id": job_id, "created": now}
        jobs.append(row)
    row.update(fields)
    row["updated"] = now
    for j in jobs:
        if j.get("state") in ("queued", "fetching", "running") and now - float(j.get("updated") or 0) > 900:
            j["state"] = "lost"
    jobs = jobs[-MAX_JOBS_KEPT:]
    tmp = JOBS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")
    tmp.replace(JOBS_FILE)


def list_jobs(limit=15):
    return list(reversed(_read_jobs()))[:limit]


def blocked_words(text: str):
    low = str(text or "").casefold()
    import pixiv_client
    extra = {"loli", "shota", "child", "kid", "toddler", "underage", "schoolgirl", "school uniform",
             "萝莉", "蘿莉", "正太", "兒童", "儿童", "幼女", "小學生", "小学生", "中學生", "中学生", "學生", "学生", "jk", "未成年"}
    hits = [t for t in set(pixiv_client.BLOCK_TAGS) | extra if t and t.casefold() in low]
    return sorted(hits)[:6]
