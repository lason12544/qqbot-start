#!/usr/bin/env python
"""Find and install ready-made GPT-SoVITS models (GPT .ckpt + SoVITS .pth) from HuggingFace.

Nothing is executed from these files by this module, but .ckpt / .pth files are pickle-based and
loading them can run code. So: only repos whose HuggingFace security scan is clean are installable,
sizes are capped, and every install records repo, license and sha256. Files live in voice-models/
(git-ignored) and never leave the machine.
"""
from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

import requests

import voice_client

HF = "https://huggingface.co"
UA = {"User-Agent": "qqbotstart-voice-models/1.0"}
MAX_FILE_BYTES = 700 * 1024 * 1024
WEIGHT_EXT = (".ckpt", ".pth")
MODEL_KEYWORDS = ("sovits", "gpt-sovits", "gpt_sovits", "gsv")
# 已知訓練腳本會產生的檔名：GPT 是 .ckpt，SoVITS 是 .pth（與 v2Pro/v2ProPlus 相容性由 api_v2 載入時判斷）


def _get(url, **kw):
    kw.setdefault("timeout", 30)
    kw.setdefault("headers", UA)
    return requests.get(url, **kw)


def _english(query: str) -> tuple[str, list]:
    import voice_hunt
    eng, games = voice_hunt.ALIASES.get(query.strip(), (query.strip(), []))
    return eng, games


def search(query: str, limit: int = 12):
    query = str(query or "").strip()
    if len(query) < 2:
        raise RuntimeError("請輸入角色名（至少 2 個字）")
    eng, games = _english(query)
    terms = list(dict.fromkeys([eng, eng + " sovits", eng + " gpt-sovits", query]))
    seen, out = set(), []
    for q in terms:
        try:
            r = _get(HF + "/api/models", params={"search": q, "limit": 30, "full": "true"})
            r.raise_for_status()
        except Exception as exc:
            if out:
                break
            raise RuntimeError("HuggingFace 搜尋失敗：" + str(exc)[:120])
        for m in r.json():
            mid = m.get("id") or ""
            low = mid.lower()
            tags = [str(x).lower() for x in (m.get("tags") or [])]
            is_sovits = any(k in low for k in MODEL_KEYWORDS) or any("sovits" in t for t in tags)
            if not is_sovits or mid in seen:
                continue
            # 角色相關：名稱或標籤含角色英文名（避免把底模／工具倉庫當成角色聲線）
            key = eng.lower().replace(" ", "")
            hit = key in low.replace("-", "").replace("_", "").replace(" ", "") or any(key in t.replace("-", "").replace("_", "") for t in tags)
            if not hit:
                continue
            seen.add(mid)
            card = m.get("cardData") or {}
            lic = card.get("license")
            out.append({
                "id": mid, "downloads": int(m.get("downloads") or 0), "likes": int(m.get("likes") or 0),
                "license": ", ".join(lic) if isinstance(lic, list) else str(lic or "未標示"),
                "gated": bool(m.get("gated")), "url": "%s/%s" % (HF, mid), "updated": str(m.get("lastModified") or "")[:10],
            })
    out.sort(key=lambda x: (x["gated"], -x["downloads"], -x["likes"]))
    return out[:limit]


def inspect(repo: str) -> dict:
    """Files, scan status, license and README excerpt — everything needed to decide before installing."""
    r = _get("%s/api/models/%s" % (HF, repo), params={"securityStatus": "true", "blobs": "true"})
    if not r.ok:
        raise RuntimeError("讀取模型資訊失敗（HTTP %s）" % r.status_code)
    j = r.json()
    if j.get("gated") or j.get("private"):
        raise RuntimeError("這個模型需要授權或是私人的，不能自動下載")
    files = []
    for s in j.get("siblings") or []:
        name = s.get("rfilename") or ""
        if name.lower().endswith(WEIGHT_EXT) or name.lower().endswith((".wav", ".mp3", ".flac", ".ogg", ".txt", ".md")):
            files.append({"name": name, "size": int(s.get("size") or (s.get("lfs") or {}).get("size") or 0)})
    sec = j.get("securityRepoStatus") or {}
    scan = {"done": bool(sec.get("scansDone")), "issues": list(sec.get("filesWithIssues") or [])}
    readme = ""
    try:
        rr = _get("%s/%s/raw/main/README.md" % (HF, repo), timeout=20)
        if rr.ok:
            readme = re.sub(r"\s+", " ", rr.text)[:900]
    except Exception:
        pass
    gpt = [f for f in files if f["name"].lower().endswith(".ckpt")]
    sov = [f for f in files if f["name"].lower().endswith(".pth")]
    refs = [f for f in files if f["name"].lower().endswith((".wav", ".mp3", ".flac", ".ogg"))]
    cd = j.get("cardData") or {}
    lic = cd.get("license")
    return {
        "repo": repo, "license": ", ".join(lic) if isinstance(lic, list) else str(lic or "未標示"),
        "scan": scan, "files": files, "gpt": gpt, "sovits": sov, "refAudio": refs, "readme": readme,
        "installable": bool(gpt and sov) and scan["done"] and not scan["issues"],
        "problems": [p for p in (
            "找不到 GPT（.ckpt）模型" if not gpt else "",
            "找不到 SoVITS（.pth）模型" if not sov else "",
            "HuggingFace 安全掃描還沒完成" if not scan["done"] else "",
            "安全掃描發現問題：" + ", ".join(scan["issues"][:3]) if scan["issues"] else "",
            "沒有附參考音檔：安裝後要另外用「找角色聲線」取一句參考音檔（3–10 秒）" if not refs else "",
        ) if p],
    }


def _pick(files, prefer: str = ""):
    """Latest epoch by name when several checkpoints exist; honour explicit choice."""
    if prefer:
        hit = [f for f in files if f["name"] == prefer]
        if hit:
            return hit[0]
    def epoch(f):
        m = re.findall(r"[eE](\d+)", f["name"])
        return int(m[-1]) if m else 0
    return sorted(files, key=epoch)[-1]


def _download(url: str, dest: Path, limit: int):
    h = hashlib.sha256()
    tmp = dest.with_suffix(dest.suffix + ".part")
    with _get(url, stream=True, timeout=60) as r:
        if not r.ok:
            raise RuntimeError("下載失敗（HTTP %s）" % r.status_code)
        size = 0
        with open(tmp, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                size += len(chunk)
                if size > limit:
                    raise RuntimeError("檔案超過大小上限")
                h.update(chunk)
                fh.write(chunk)
    tmp.replace(dest)
    return h.hexdigest()


def install(repo: str, label: str, lang: str = "zh", ref: dict | None = None, gpt_name: str = "", sovits_name: str = "") -> dict:
    """Download the weights, optionally a reference clip, and add a voice that carries its own model."""
    info = inspect(repo)
    if not info["installable"]:
        raise RuntimeError("不能安裝：" + "；".join(info["problems"]) if info["problems"] else "不能安裝")
    g = _pick(info["gpt"], gpt_name)
    s = _pick(info["sovits"], sovits_name)
    for f in (g, s):
        if f["size"] > MAX_FILE_BYTES:
            raise RuntimeError("%s 太大（%d MB），超過上限" % (f["name"], f["size"] >> 20))
    voice_client.MODELS_DIR.mkdir(exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9_\-]", "", repo.split("/")[-1])[:40] or "model"
    dest_dir = voice_client.MODELS_DIR / slug
    dest_dir.mkdir(exist_ok=True)
    hashes = {}
    paths = {}
    for kind, f in (("gpt", g), ("sovits", s)):
        dest = dest_dir / Path(f["name"]).name
        if not dest.exists() or dest.stat().st_size != f["size"]:
            hashes[kind] = _download("%s/%s/resolve/main/%s" % (HF, repo, f["name"]), dest, MAX_FILE_BYTES)
        paths[kind] = "%s/%s" % (slug, dest.name)
    cfg = voice_client.load_config()
    taken = {v["id"] for v in cfg["voices"]}
    base = re.sub(r"[^A-Za-z0-9_\-]", "", slug)[:24] or "model"
    vid, n = base, 2
    while vid in taken:
        vid = "%s_%d" % (base, n)
        n += 1
    voice = {
        "id": vid, "label": (label or slug).strip()[:60], "engine": "gptsovits", "edgeVoice": "zh-HK-HiuGaaiNeural",
        "rate": 0, "pitch": 0, "refAudio": "", "refText": "", "refLang": lang, "textLang": lang,
        "model": {"gpt": paths["gpt"], "sovits": paths["sovits"], "repo": repo, "license": info["license"]},
    }
    needs_ref = True
    if ref and ref.get("src") and ref.get("text"):
        import voice_hunt
        voice_client.REF_DIR.mkdir(exist_ok=True)
        rp = voice_client.REF_DIR / (vid + ".wav")
        voice_hunt.fetch_clip(ref["src"], rp)
        voice.update({"refAudio": rp.name, "refText": str(ref["text"]).strip()[:300]})
        needs_ref = False
    cfg["voices"].append(voice)
    saved = voice_client.save_config(cfg)
    return {"voiceId": vid, "gpt": paths["gpt"], "sovits": paths["sovits"], "sha256": hashes,
            "needsRef": needs_ref, "voices": len(saved["voices"])}
