#!/usr/bin/env python
"""qq-media MCP server: reverse image search + Pixiv image sending for qq-bridge.

Tools exposed to the QQ agent:
  - image_search  以圖搜圖（SauceNAO + trace.moe + optional Google Vision）
  - pixiv_send    按群白名單從 Pixiv 搜圖並發到本群（R18 可走 QQ 合併轉發）

All credentials (SauceNAO key, Pixiv refresh token) live in local files under
QQbridge/state and are never returned to the model.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import re
import sys
from urllib.parse import urlencode, urlparse

import aiohttp
from PIL import Image
from mcp.server.fastmcp import FastMCP

import common
import pixiv_client

try:
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

mcp = FastMCP(
    "qq-media",
    instructions=(
        "QQ 群用嘅圖片工具：以圖搜圖、Pixiv 發圖。每個工具都要傳目前會話嘅 key 同 token（由喚醒提示裡面取得）。"
        "所有密鑰都只存本機，唔會出現喺工具結果。"
    ),
)

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_PAGES_PER_ARTWORK = 12
MAX_IMAGES_PER_BATCH = 4  # bridge send-image 每次最多收 4 張


# ─────────────────────────── bridge helpers ───────────────────────────

async def _bridge(path: str, *, method: str = "GET", payload=None, agent_token: str = "", timeout: int = 60):
    headers = {"x-console-token": common.console_token()}
    if agent_token:
        headers["x-agent-token"] = agent_token
    timeout_cfg = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(timeout=timeout_cfg) as sess:
        kwargs = {"headers": headers}
        if method == "POST":
            headers["content-type"] = "application/json"
            kwargs["data"] = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        async with sess.request(method, common.bridge_base() + path, **kwargs) as resp:
            try:
                data = await resp.json(content_type=None)
            except Exception:
                data = {"ok": False, "error": "bridge 回應不是 JSON（HTTP %s）" % resp.status}
            if resp.status >= 400 or data.get("ok") is False:
                raise RuntimeError(str(data.get("error") or ("bridge HTTP %s" % resp.status)))
            return data


async def _recent(key: str, limit: int = 100):
    q = urlencode({"key": key, "limit": limit})
    try:
        return (await _bridge("/api/socialV2/recent?" + q, timeout=30)).get("messages") or []
    except Exception:
        return []


def _img_media(msg):
    return [m for m in (msg.get("media") or []) if isinstance(m, dict) and m.get("kind") == "image"]


def _find_msg(messages, ref: str):
    ref = str(ref or "").strip()
    for m in messages:
        if str(m.get("messageId") or "") == ref or str(m.get("seq") or "") == ref:
            return m
    return None


async def _resolve_target(key: str, token: str, message_id: str):
    """Return (payload_message_id, description). Understands reply-to-image."""
    messages = await _recent(key)
    if not messages:
        return (str(message_id), "recent unavailable; try given id") if message_id else (None, "no recent messages")

    def quoted_of(msg):
        if not msg:
            return None
        rid = msg.get("replyToMessageId")
        if not rid:
            return None
        return _find_msg(messages, str(rid))

    if message_id:
        m = _find_msg(messages, str(message_id))
        if m:
            if _img_media(m):
                return m.get("messageId") or str(m.get("seq")), "given message"
            q = quoted_of(m)
            if q and _img_media(q):
                return q.get("messageId") or str(q.get("seq")), "quoted message"
            return None, "呢條訊息冇圖片（亦唔係引用緊有圖嘅訊息）"
        return str(message_id), "not in recent; use given id"
    # 冇指定：由最新掃返轉頭，揀第一條有圖（或引用有圖）嘅訊息
    for m in reversed(messages):
        if m.get("isSelf"):
            continue
        if _img_media(m):
            return m.get("messageId") or str(m.get("seq")), "latest image message"
        q = quoted_of(m)
        if q and _img_media(q):
            return q.get("messageId") or str(q.get("seq")), "latest reply-to-image message"
    return None, "最近冇搵到有圖嘅訊息"


async def _image_bytes_for(key: str, token: str, message_id: str = "", url: str = ""):
    if url:
        u = str(url).strip()
        p = urlparse(u)
        if p.scheme not in ("http", "https"):
            raise RuntimeError("url 必須係 http(s) 網址")
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.get(u) as r:
                if r.status != 200:
                    raise RuntimeError("下載圖片失敗 HTTP %d" % r.status)
                data = await r.read()
                ctype = (r.headers.get("content-type") or "image/jpeg").split(";")[0].strip()
        if len(data) > MAX_IMAGE_BYTES:
            raise RuntimeError("圖片太大")
        return data, ctype, "url"
    target, how = await _resolve_target(key, token, message_id)
    if not target:
        raise RuntimeError(how)
    q = urlencode({"key": key, "messageId": str(target)})
    data = await _bridge("/api/images/message?" + q, agent_token=token, timeout=120)
    images = [i for i in (data.get("images") or []) if i.get("data") and str(i.get("mimeType") or "").startswith("image/")]
    if not images:
        notes = "；".join(str(i.get("text") or "") for i in (data.get("images") or []) if i.get("text"))
        raise RuntimeError("攞唔到圖片 bytes" + ("：" + notes[:200] if notes else "（可能係動圖壓縮失敗或已過期）"))
    first = images[0]
    try:
        raw = base64.b64decode(first["data"])
    except Exception:
        raise RuntimeError("圖片 base64 解碼失敗")
    return raw, first.get("mimeType") or "image/jpeg", how


# ─────────────────────────── SauceNAO ───────────────────────────

def _saucenao_lines(payload):
    results = payload.get("results") or []
    header = payload.get("header") or {}
    if not results:
        return ["SauceNAO：冇匹配結果"]

    def _sim_value(r):
        try:
            return float((r.get("header") or {}).get("similarity") or -1)
        except Exception:
            return -1.0

    # 自己再排一次，保證第 1 條永遠係最高相似度（唔會因為 API 排序變化而漏咗最高分）。
    ordered = sorted(results, key=_sim_value, reverse=True)
    lines = ["SauceNAO 結果（相似度由高至低；第 1 條係最高相似度候選，唔論高低都要照報，並講明相似度百分比）："]
    for i, r in enumerate(ordered[:5], 1):
        h = r.get("header") or {}
        d = r.get("data") or {}
        sim = str(h.get("similarity") or "?")
        sim = sim if sim.endswith("%") else sim + "%"
        idx = str(h.get("index_name") or h.get("index_id") or "")
        title = d.get("title") or d.get("jp_name") or d.get("eng_name") or d.get("source") or ""
        author = d.get("author_name") or d.get("author") or d.get("member_name") or d.get("creator") or ""
        extra = []
        pixiv_url = ""
        if d.get("pixiv_id"):
            extra.append("Pixiv #%s" % d["pixiv_id"])
            pixiv_url = "https://www.pixiv.net/artworks/%s" % d["pixiv_id"]
        if d.get("characters"):
            extra.append("角色：" + str(d.get("characters"))[:80])
        if d.get("material"):
            extra.append("作品：" + str(d.get("material"))[:80])
        urls = d.get("ext_urls") or []
        links = [str(u) for u in urls if u]
        if pixiv_url and pixiv_url not in links:
            # 有 pixiv_id 就一定要附 Pixiv 作品連結，唔止靠 ext_urls[0]。
            links.insert(0, pixiv_url)
        parts = ["%d. %s相似度 %s" % (i, "【最高】" if i == 1 else "", sim)]
        if idx:
            parts.append(idx)
        if title:
            parts.append(str(title))
        if author:
            parts.append("作者：" + str(author))
        if extra:
            parts.extend(extra)
        lines.append(" · ".join(parts))
        for link in links[:3]:
            lines.append("   連結：" + link)
    return lines


async def _saucenao(image: bytes, mime: str, api_key: str):
    form = aiohttp.FormData()
    form.add_field("file", image, filename="query.jpg", content_type=mime or "image/jpeg")
    form.add_field("output_type", "2")
    form.add_field("api_key", api_key)
    form.add_field("db", "999")
    form.add_field("numres", "6")
    form.add_field("testmode", "0")
    timeout = aiohttp.ClientTimeout(total=45)
    async with aiohttp.ClientSession(timeout=timeout) as sess:
        async with sess.post("https://saucenao.com/search.php", data=form,
                             headers={"user-agent": "Mozilla/5.0 (qq-media local tool)"}) as r:
            text = await r.text()
            if r.status != 200:
                return ["SauceNAO：HTTP %d %s" % (r.status, text[:200].replace("\n", " "))]
            try:
                payload = json.loads(text)
            except Exception:
                return ["SauceNAO：回應解析失敗"]
            if (payload.get("header") or {}).get("status") not in (0, None):
                return ["SauceNAO：" + str((payload.get("header") or {}).get("message") or "錯誤")]
            return _saucenao_lines(payload)


# ─────────────────────────── trace.moe / Google Vision ───────────────────────────

def _fmt_sec(v):
    try:
        v = int(float(v))
        return "%d:%02d" % (v // 60, v % 60)
    except Exception:
        return "?"


async def _tracemoe(image: bytes, mime: str):
    form = aiohttp.FormData()
    form.add_field("file", image, filename="query.jpg", content_type=mime or "image/jpeg")
    timeout = aiohttp.ClientTimeout(total=20)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.post("https://api.trace.moe/search?anilistInfo&cutBorders", data=form) as r:
                if r.status != 200:
                    return ["trace.moe：HTTP %d" % r.status]
                data = await r.json(content_type=None)
    except Exception as exc:
        return ["trace.moe：無法連線（%s）" % type(exc).__name__]
    result = data.get("result") or []
    if not result:
        return ["trace.moe：冇動畫截圖匹配"]
    lines = ["trace.moe（動畫截圖）："]
    for i, item in enumerate(result[:3], 1):
        an = item.get("anilist") or {}
        titles = an.get("title") or {}
        title = titles.get("chinese") or titles.get("native") or titles.get("romaji") or titles.get("english") or ""
        sim = round(float(item.get("similarity") or 0) * 100)
        ep = item.get("episode")
        seg = "%s – %s" % (_fmt_sec(item.get("from")), _fmt_sec(item.get("to")))
        line = "%d. %s · 相似度 %d%%" % (i, title or "?", sim)
        if ep is not None:
            line += " · 第 %s 集" % ep
        line += " · " + seg
        if an.get("siteUrl"):
            line += " · " + str(an["siteUrl"])
        lines.append(line)
    return lines


async def _google_vision(image: bytes, api_key: str):
    b64 = base64.b64encode(image).decode("ascii")
    payload = {"requests": [{"image": {"content": b64},
                             "features": [{"type": "WEB_DETECTION", "maxResults": 10}]}]}
    timeout = aiohttp.ClientTimeout(total=45)
    url = "https://vision.googleapis.com/v1/images:annotate?key=" + api_key
    try:
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.post(url, json=payload) as r:
                data = await r.json(content_type=None)
                if r.status != 200:
                    msg = (((data or {}).get("error") or {}).get("message") or "")[:200]
                    return ["Google Vision：HTTP %d %s" % (r.status, msg)]
    except Exception as exc:
        return ["Google Vision：無法連線（%s）" % type(exc).__name__]
    resp = ((data.get("responses") or [{}])[0]).get("webDetection") or {}
    lines = ["Google Vision（全網）："]
    labels = resp.get("bestGuessLabels") or []
    if labels:
        lines.append("最佳猜測：" + "；".join(str(x.get("label") or "") for x in labels[:3] if x))
    ents = resp.get("webEntities") or []
    if ents:
        lines.append("相關實體：" + "、".join(str(x.get("description") or "") for x in ents[:6] if x.get("description")))
    pages = resp.get("pagesWithMatchingImages") or []
    for p in pages[:4]:
        lines.append("出現頁面：" + str(p.get("url") or ""))
    sims = resp.get("visuallySimilarImages") or []
    for p in sims[:3]:
        lines.append("相似圖：" + str(p.get("url") or ""))
    if len(lines) == 1:
        lines.append("（冇結果）")
    return lines


# ─────────────────────────── MCP tools ───────────────────────────

async def search_image_core(image: bytes, mime: str, how: str = "uploaded") -> str:
    """Run all configured reverse-image search engines and combine the text result."""
    secrets = common.read_secrets()
    sauce_key = str(secrets.get("sauceNaoApiKey") or "").strip()
    vision_key = str(secrets.get("googleVisionApiKey") or "").strip()
    tasks = []
    labels = []
    if sauce_key:
        tasks.append(_saucenao(image, mime, sauce_key)); labels.append("SauceNAO")
    else:
        labels.append("SauceNAO"); tasks.append(asyncio.sleep(0, result=["SauceNAO：未設定 API key（管理員去控制台「圖片 / Pixiv」填）"]))
    tasks.append(_tracemoe(image, mime)); labels.append("trace.moe")
    if vision_key:
        tasks.append(_google_vision(image, vision_key)); labels.append("Google Vision")
    results = await asyncio.gather(*tasks, return_exceptions=True)
    out = ["【以圖搜圖】（%s）" % how]
    for lab, res in zip(labels, results):
        if isinstance(res, Exception):
            out.append(lab + "：查詢失敗（" + type(res).__name__ + "）")
        else:
            out.extend(res)
    out.append(
        "【上報規則】SauceNAO 第 1 條係最高相似度候選：唔論分數高低都要照報，明確講出相似度幾多 %、"
        "作品／角色同來源連結。分數低就照講「最高分只得 XX%，屬低可信度候選，唔確定係正主」，"
        "但唔可以隱瞞最高分候選或者只講「唔敢報出處」。Pixiv 結果要附上 pixiv 作品連結。"
    )
    return "\n".join(out)[:6000]


@mcp.tool()
async def image_search(key: str, token: str, message_id: str = "", url: str = "") -> str:
    """以圖搜圖：當群友回覆圖片打「搜圖」、或叫你查圖片來源時使用。

    key: 目前會話 key（例如 group:100000001）。token: 喚醒提示內的【會話令牌】。
    message_id: 要搜嘅圖片訊息 messageId 或本地 seq。可以係引用圖片嗰條訊息（工具會跟 replyToMessageId 搵返原圖）。
                留空＝自動搵最近一條有圖嘅訊息。url: 或者直接傳公開圖片網址。
    回傳：SauceNAO（ACG/Pixiv，逐條列相似度）、trace.moe（動畫截圖），有設定就加 Google Vision 全網結果。
    SauceNAO 最高相似度候選唔論幾低都要照報，並講明相似度百分比；低分就註明僅供參考，唔好收埋。
    """
    canonical = common.canonical_key(key)
    if not canonical:
        return "❌ key 格式錯誤（應為 group:群號 或 private:QQ號）"
    if not common.verify_agent_token(canonical, token):
        return "❌ 會話令牌無效（token 同 key 唔配），已拒絕。"
    try:
        image, mime, how = await _image_bytes_for(canonical, token, message_id, url)
    except Exception as exc:
        return "❌ 攞唔到要搜嘅圖：" + str(exc)[:300]
    return await search_image_core(image, mime, how)


def _pixiv_link(candidate: dict) -> str:
    page = str(candidate.get("page") or "").strip()
    if page.startswith(("http://", "https://")):
        return page
    iid = str(candidate.get("id") or "").strip()
    return "https://www.pixiv.net/artworks/%s" % iid if iid else ""


def _pixiv_caption(chosen) -> str:
    """Caption sent together with the image(s); always keeps the artwork link(s)."""
    parts = []
    for c in chosen:
        bits = []
        title = str(c.get("title") or "").strip()
        author = str(c.get("author") or "").strip()
        link = _pixiv_link(c)
        if title:
            bits.append("《%s》" % title[:45])
        if author:
            bits.append("by " + author[:30])
        if link:
            bits.append(link)
        if bits:
            parts.append(" — ".join(bits))
    text = "\n".join(parts)
    if len(text) <= 290:
        return text
    # 太長就只留連結（每張一行），確保 bridge 截 300 字時唔會截走連結。
    links = [l for l in (_pixiv_link(c) for c in chosen) if l]
    return "\n".join(links)[:290]


@mcp.tool()
async def pixiv_send(key: str, token: str, query: str = "", rating: str = "auto", count: int = 1) -> str:
    """從 Pixiv 搵圖並發到而家呢個群或私聊（受管理員控制台嘅按群／按人 R17/R18 白名單限制）。

    key: 目前會話 key（group:群號 或 private:QQ號）。token: 喚醒提示內的【會話令牌】。
    query: 角色名（例如 流螢、芙寧娜、初音ミク）或關鍵詞；留空＝隨機熱門圖。
    rating: auto（預設，用呢個群／人呢個私聊允許嘅最高級別）／r17（不露點）／r18（成人向）。
    count: 1–2 個作品（每幅作品會自動包括所有分頁，例如 2 頁就兩張都發）。
    R18 會自動用 QQ 合併轉發（群用群轉發、私聊用私聊轉發；若管理員開咗）。群／人未開放該級別會被拒絕，唔好自己繞過。
    發送時會自動連埋作品標題、作者同 Pixiv 連結（https://www.pixiv.net/artworks/...）一齊發到本群／私聊，
    回傳結果亦會列出連結；成功後可以自然講一句收尾，失敗照實講。
    """
    canonical = common.canonical_key(key)
    if not canonical:
        return "❌ key 格式錯誤（應為 group:群號 或 private:QQ號）"
    if not common.verify_agent_token(canonical, token):
        return "❌ 會話令牌無效（token 同 key 唔配），已拒絕。"
    kind, target_id = canonical.split(":", 1)
    policy = common.read_policy()
    if kind == "group":
        gp = (policy.get("groups") or {}).get(target_id) or {}
        scope_label = "此群"
    else:
        gp = (policy.get("privates") or {}).get(target_id) or {}
        scope_label = "呢個私聊對象"
    allowed = [r for r in ("r17", "r18") if gp.get(r) is True]
    if not allowed:
        return "❌ %s未開放圖片功能。請管理員去控制台「圖片 / Pixiv」白名單勾選 R17 或 R18。" % scope_label
    want = str(rating or "auto").lower()
    if want in ("", "auto"):
        want = "r18" if "r18" in allowed else "r17"
    if want not in ("r17", "r18"):
        return "❌ rating 只能是 auto / r17 / r18"
    if want not in allowed:
        return "❌ %s只開放 %s，未開放 %s。" % (scope_label, "、".join(x.upper() for x in allowed), want.upper())
    try:
        cnt = max(1, min(2, int(count or 1)))
    except Exception:
        cnt = 1
    q = str(query or "").strip()
    if q in ("澀圖", "涩图", "色圖", "色图", "來張", "來一張", "随机", "隨機"):
        q = ""
    # 喺 thread 入面做同步 pixiv/requests 工作
    try:
        cands, tried = await asyncio.to_thread(pixiv_client.search_candidates, q, want, 14)
    except Exception as exc:
        return "❌ Pixiv 搜尋失敗：" + str(exc)[:300]
    if not cands:
        return "❌ Pixiv 搵唔到符合 %s 嘅圖（query=%s）。" % (want.upper(), q or "（空）")

    chosen_artworks = []
    last = ""
    for c in cands:
        if len(chosen_artworks) >= cnt:
            break
        try:
            pages = await asyncio.to_thread(pixiv_client.illust_pages, c, MAX_PAGES_PER_ARTWORK)
        except Exception as exc:
            last = str(exc)
            continue
        fetched = []
        for pg in pages:
            try:
                data, mime = await asyncio.to_thread(pixiv_client.fetch_image, pg)
                fetched.append({
                    "data": base64.b64encode(data).decode("ascii"),
                    "mimeType": mime,
                })
            except Exception as exc:
                last = str(exc)
                continue
        if not fetched:
            continue
        try:
            declared = int((pages[0] if pages else {}).get("page_count") or 0)
        except Exception:
            declared = 0
        chosen_artworks.append({
            "candidate": c,
            "images": fetched,
            "declared_pages": max(declared, len(pages), len(fetched)),
        })
    if not chosen_artworks:
        return "❌ 搵到圖但下載／壓縮失敗：" + (last or "未知")

    # 每幅作品所有分頁攤平；bridge 每次最多 4 張，所以分批發（唔會再漏第 2 頁）。
    flat = []
    for ai, art in enumerate(chosen_artworks):
        for img in art["images"]:
            flat.append((ai, img))
    batches = [flat[i:i + MAX_IMAGES_PER_BATCH] for i in range(0, len(flat), MAX_IMAGES_PER_BATCH)]
    sent_images = 0
    forward_used = False
    for batch in batches:
        art_ids = sorted({ai for ai, _ in batch})
        caption = _pixiv_caption([chosen_artworks[ai]["candidate"] for ai in art_ids])
        images_payload = [{"data": img["data"], "mimeType": img["mimeType"]} for _, img in batch]
        try:
            res = await _bridge("/api/socialV2/send-image", method="POST",
                                payload={"key": canonical, "images": images_payload, "rating": want,
                                         "caption": caption, "forward": want == "r18"},
                                agent_token=token, timeout=120)
        except Exception as exc:
            if sent_images == 0:
                return "❌ 發送失敗：" + str(exc)[:300]
            return "⚠️ 已發送 %d 張，之後嗰批發送失敗：%s" % (sent_images, str(exc)[:250])
        sent_images += len(images_payload)
        forward_used = forward_used or bool(res.get("forward"))

    lines = ["【已發送 %d 張 · %s · %s】" % (sent_images, want.upper(), "合併轉發" if forward_used else "直接訊息")]
    for art in chosen_artworks:
        c = art["candidate"]
        got = len(art["images"])
        total = art["declared_pages"]
        page_info = ""
        if total > 1:
            page_info = (" · 共 %d 頁" % total) if got == total else (" · 已發 %d/%d 頁" % (got, total))
        lines.append("《%s》— %s · Pixiv #%s · %s%s" % (
            c.get("title") or "?", c.get("author") or "?", c.get("id") or "?", c.get("page") or "", page_info))
    dest_label = "本群" if kind == "group" else "呢個私聊"
    lines.append("提示：圖片（包括同一作品嘅所有分頁）同上面嘅 Pixiv 連結已經發到%s。可以自然講一句收尾，唔使長篇解釋。" % dest_label)
    return "\n".join(lines)[:1500]


# ─────────────────────────── 語音（TTS） ───────────────────────────

import voice_client  # noqa: E402


@mcp.tool()
async def voice_say(key: str, token: str, text: str, voice: str = "") -> str:
    """用 TTS 將一句話變成語音，當 QQ 語音發到本群／私聊（聲線喺控制台「語音」設定）。

    key/token: 目前會話 key 同【會話令牌】。text: 要講嘅內容（口語、短句，最多約 200 字；唔好放網址或 emoji）。
    voice: 聲線 id 或名稱（留空＝呢個群／人嘅設定聲線或預設聲線）。群友要求「用某某嘅聲線講」就傳嗰個名稱（例如「流螢」）；
      唔肯定有邊啲聲線就傳 "list" 查；指定咗但冇呢個聲線會回錯誤同可用清單，唔好偷偷改用預設聲線。
      只係今次用指定聲線，下一句起仍然用預設聲線。控制台可加 Edge-TTS 聲線或 GPT-SoVITS 克隆聲線（例如角色聲）。
    語音係「開口說話」嘅強表達，唔好每句都用；有人叫你講句話／發語音，或者真係值得用聲音講先用。
    成功後唔使再用文字重複同一句。失敗照實講。
    """
    canonical = common.canonical_key(key)
    if not canonical:
        return "❌ key 格式錯誤（應為 group:群號 或 private:QQ號）"
    if not common.verify_agent_token(canonical, token):
        return "❌ 會話令牌無效（token 同 key 唔配），已拒絕。"
    cfg = voice_client.load_config()
    if not voice_client.conversation_enabled(cfg, canonical):
        return "❌ 呢度未開放語音（管理員可喺控制台「語音」開啟）。"
    listing = "；".join("%s（id=%s%s）" % (x.get("label") or x["id"], x["id"], "，預設" if x["id"] == cfg.get("defaultVoice") else "")
                        for x in cfg["voices"])
    wanted = str(voice or "").strip()
    if wanted.lower() in ("?", "list", "列表", "聲線", "聲線列表"):
        return "可用聲線：" + listing + "。用 voice 傳 id 或名稱；留空就用這個群／人嘅設定聲線或預設聲線。"
    if wanted:
        # 指定咗聲線就一定要搵到：搵唔到唔可以悄悄退回預設聲線（否則「用流螢講」會用錯聲仲話成功）
        v = voice_client.match_voice(cfg, wanted)
        if not v:
            return "❌ 冇「%s」呢個聲線。可用聲線：%s。請用其中一個，或者照實同對方講未有呢個聲線（管理員可喺控制台「找角色聲線」加）。" % (wanted, listing)
    else:
        v = voice_client.find_voice(cfg, "", canonical)
    if not v:
        return "❌ 未設定任何聲線。"
    try:
        data, ext = await asyncio.to_thread(voice_client.synth, text, v, cfg)
    except Exception as exc:
        return "❌ 語音生成失敗：" + str(exc)[:250]
    audio_dir = common.bridge_dir() / "audio"
    audio_dir.mkdir(exist_ok=True)
    name = "tts_%s.%s" % (uuid.uuid4().hex[:10], ext)
    (audio_dir / name).write_bytes(data)
    try:
        res = await _bridge("/api/socialV2/send-voice", method="POST",
                            payload={"key": canonical, "voice": name, "label": "tts"},
                            agent_token=token, timeout=90)
    except Exception as exc:
        return "❌ 發送語音失敗：" + str(exc)[:250]
    finally:
        # 發完就刪暫存音檔，避免語音庫堆積
        async def _rm():
            await asyncio.sleep(120)
            try:
                (audio_dir / name).unlink()
            except Exception:
                pass
        asyncio.create_task(_rm())
    return "✅ 已用「%s」發出語音（%s）。唔使再用文字重複同一句。" % (v.get("label") or v["id"], res.get("detail") or ext)


# ─────────────────────────── ComfyUI 畫圖 ───────────────────────────

import time  # noqa: E402
import uuid  # noqa: E402
import comfy_client  # noqa: E402

_COMFY_LOCK = asyncio.Lock()
_COMFY_JOBS: dict = {}
_COMFY_PENDING = 0
COMFY_MAX_PENDING = 4
COMFY_MAX_REFS = 4


def _split_queries(text: str):
    """「芙寧娜、流螢」「Furina | Firefly」「a; b」→ 每個角色一條搜尋詞。"""
    parts = re.split(r"\s*(?:[|;,，、；／/]|\band\b|\s和\s|\s與\s|\s跟\s)\s*", str(text or "").strip())
    out = []
    for p in parts:
        p = p.strip()
        if p and p not in out:
            out.append(p)
    return out[:COMFY_MAX_REFS]


async def _comfy_pixiv_ref(pixiv_id: str, query: str, rating: str, skip_ids=()):
    """Return (jpeg bytes, pixiv link, candidate). Honors BLOCK_TAGS / R-18G filtering."""
    pid = re.sub(r"\D", "", str(pixiv_id or ""))
    if pid:
        def _detail():
            api = pixiv_client.login()
            d = api.illust_detail(int(pid))
            it = pixiv_client._get(d, "illust")
            if not it:
                raise RuntimeError("搵唔到作品 %s" % pid)
            if pixiv_client._blocked(it):
                raise RuntimeError("該作品含被禁止嘅標籤，已拒絕")
            tags = {str(t).casefold() for t in pixiv_client._illust_tags(it)}
            if tags & {t.casefold() for t in pixiv_client.GORE_TAGS}:
                raise RuntimeError("該作品屬 R-18G／獵奇，已拒絕")
            if pixiv_client._effective_x_restrict(it) and rating != "r18":
                raise RuntimeError("該作品係成人向，當前唔係 R18 會話，已拒絕")
            return pixiv_client._norm(it)
        cand = await asyncio.to_thread(_detail)
    else:
        # 參考圖一律用 r17（不露點）候選：成人向圖做參考容易令新圖崩壞，而且 r17 夠睇清角色設計。
        cands, _ = await asyncio.to_thread(pixiv_client.search_candidates, query, "r17", 12)
        cands = [c for c in cands if str(c.get("id")) not in set(skip_ids)]
        if not cands:
            raise RuntimeError("Pixiv 搵唔到「%s」嘅參考圖" % query)

        # 參考圖最好係單人作品：CP 圖／多人圖會令新圖多出第三個人或混埋外觀。
        def _multi(c):
            title = str(c.get("title") or "")
            tags = {str(t).casefold() for t in (c.get("tags") or [])}
            return bool(re.search(r"\s[x×&]\s|×|＆", title)) or bool(
                tags & {"カップリング", "cp", "百合", "腐向け", "複数人", "2人", "二人", "multiple girls", "2girls"})
        school = ("教室", "学校", "學校", "学園", "學園", "制服", "校服", "school", "classroom", "uniform", "JK", "セーラー")

        def _schoolish(c):
            text = (str(c.get("title") or "") + " " + " ".join(str(t) for t in (c.get("tags") or []))).casefold()
            return any(w.casefold() in text for w in school)

        sugg = {t.casefold() for t in pixiv_client.SUGGESTIVE_TAGS}

        def _suggestive(c):
            text = str(c.get("title") or "").casefold()
            tags = {str(t).casefold() for t in (c.get("tags") or [])}
            return bool(tags & sugg) or any(w in text for w in ("诱惑", "誘惑", "エロ", "sexy", "lewd"))

        # 學校題材一律唔用做參考；其餘按「單人 + 唔擦邊」→「單人」→ 其他 揀。
        cands = [c for c in cands if not _schoolish(c)]
        if not cands:
            raise RuntimeError("Pixiv「%s」嘅候選都係學校題材，已跳過；請換個關鍵詞" % query)
        ranked = ([c for c in cands if not _multi(c) and not _suggestive(c)]
                  or [c for c in cands if not _multi(c)] or cands)
        cand = ranked[0]
    pages = await asyncio.to_thread(pixiv_client.illust_pages, cand, 1)
    data, _mime = await asyncio.to_thread(pixiv_client.fetch_image, pages[0], 1280, 1_800_000)
    return data, _pixiv_link(cand), cand


def _job_view(job):
    return {k: v for k, v in job.items() if k != "task"}


async def _comfy_job(job_id, canonical, token, want, prompt, sources, mode, aspect):
    """sources: list of dicts {kind: message|url|pixiv_id|pixiv_query, value, label}. 背景先攞參考圖再畫。"""
    global _COMFY_PENDING
    job = _COMFY_JOBS[job_id]
    refs, labels, links, notes = [], [], [], []
    try:
        job["state"] = "fetching"
        comfy_client.record_job(job_id, state="fetching")
        used_ids = []
        for src in sources:
            if src["kind"] in ("message", "url"):
                data, _m, how = await _image_bytes_for(canonical, token,
                                                       src["value"] if src["kind"] == "message" else "",
                                                       src["value"] if src["kind"] == "url" else "")
                refs.append(data)
                labels.append(src.get("label") or "")
                notes.append("人設圖")
            else:
                data, link, cand = await _comfy_pixiv_ref(
                    src["value"] if src["kind"] == "pixiv_id" else "",
                    src["value"] if src["kind"] == "pixiv_query" else "", want, used_ids)
                used_ids.append(str(cand.get("id")))
                refs.append(data)
                labels.append(src.get("label") or (src["value"] if src["kind"] == "pixiv_query" else ""))
                links.append(link)
                notes.append("Pixiv《%s》" % (cand.get("title") or "?")[:30])
        job["refs"] = notes
        comfy_client.record_job(job_id, state="queued", refs=notes, links=links)
        async with _COMFY_LOCK:
            job["state"] = "running"
            comfy_client.record_job(job_id, state="running", started=time.time())
            data, info = await asyncio.to_thread(
                comfy_client.generate, prompt, refs, mode, want, aspect, None, 300, labels)
        mode_name = {"qwen_edit": "Qwen 編輯", "sdxl": "SDXL/Illustrious", "z_image": "Z-Image"}.get(info["mode"], info["mode"])
        caption = "AI 生成（%s · %ss · seed %s）" % (mode_name, info["seconds"], info["seed"])
        if links:
            caption += "\n參考：" + "\n".join(links)
        await _bridge("/api/socialV2/send-image", method="POST",
                      payload={"key": canonical, "images": [{"data": base64.b64encode(data).decode("ascii"),
                                                             "mimeType": "image/jpeg"}],
                               "rating": want, "caption": caption[:290], "forward": want == "r18"},
                      agent_token=token, timeout=120)
        job["state"] = "done"
        job["info"] = info
        comfy_client.record_job(job_id, state="done", info=info)
    except Exception as exc:
        job["state"] = "failed"
        job["error"] = str(exc)[:300]
        comfy_client.record_job(job_id, state="failed", error=str(exc)[:300])
        try:
            await _bridge("/api/socialV2/send-message", method="POST",
                          payload={"key": canonical, "messages": ["畫圖失敗：" + str(exc)[:150]]},
                          agent_token=token, timeout=30)
        except Exception:
            pass
    finally:
        _COMFY_PENDING = max(0, _COMFY_PENDING - 1)
        while len(_COMFY_JOBS) > 30:
            _COMFY_JOBS.pop(next(iter(_COMFY_JOBS)))


@mcp.tool()
async def comfy_draw(key: str, token: str, prompt: str, mode: str = "auto", rating: str = "r17",
                     message_id: str = "", url: str = "", pixiv_id: str = "", pixiv_query: str = "",
                     aspect: str = "3:4") -> str:
    """用本機 ComfyUI 畫圖，完成後自動發到本群／私聊（背景搵參考圖再生成，約 20–90 秒，呢個工具會即刻返回）。

    key/token: 目前會話 key 同【會話令牌】。prompt: 想畫嘅內容（英文最穩；描述場景／動作／服裝，多角色時寫清楚各人做乜）。
    參考圖來源（可組合，最多 4 張，都冇就純文字生圖）：
      message_id: 群友發嘅人設圖訊息（或引用有圖嘅訊息）；url: 公開圖片網址；
      pixiv_id: 指定 Pixiv 作品 id（多個用逗號分隔）；
      pixiv_query: 叫我上 Pixiv 搜參考圖。**多個角色用「、」或「|」分隔，每個角色各搜一張**，
        例如「芙寧娜、流螢」→ 搜兩張再畫兩人同框（會跳過未成年／R-18G 標籤）。
    mode: auto／qwen_edit（參考圖→新場景，支援多角色同框，SFW/擦邊）／sdxl（成人向 Illustrious，r18；
      單張參考會用 IP-Adapter，多角色時靠 prompt 寫角色名同外觀）／z_image（純文字）。
    rating: r17（預設）或 r18（成人向，只有該群／人已開放 R18 先得）。aspect: 1:1／3:4／4:3／9:16／16:9（多角色建議 4:3 或 16:9）。
    規則：只畫明確成年嘅虛構角色；未成年／學生／兒童字眼會被拒絕。同一時間只畫一張，排隊最多 4 張。
    收到「已受理」後講一句「畫緊，稍等」就好，唔好重複呼叫；失敗結果系統會自動通知。
    """
    global _COMFY_PENDING
    canonical = common.canonical_key(key)
    if not canonical:
        return "❌ key 格式錯誤（應為 group:群號 或 private:QQ號）"
    if not common.verify_agent_token(canonical, token):
        return "❌ 會話令牌無效（token 同 key 唔配），已拒絕。"
    kind, target_id = canonical.split(":", 1)
    policy = common.read_policy()
    gp = ((policy.get("groups") if kind == "group" else policy.get("privates")) or {}).get(target_id) or {}
    allowed = [r for r in ("r17", "r18") if gp.get(r) is True]
    if not allowed:
        return "❌ 呢度未開放圖片功能。請管理員去控制台「圖片 / Pixiv」白名單勾選 R17 或 R18。"
    want = str(rating or "r17").lower()
    if want in ("", "auto"):
        want = "r17" if "r17" in allowed else "r18"
    if want not in ("r17", "r18"):
        return "❌ rating 只能係 r17 或 r18"
    if want not in allowed:
        return "❌ 呢度未開放 %s，只開放 %s。" % (want.upper(), "、".join(x.upper() for x in allowed))
    prompt = str(prompt or "").strip()
    if len(prompt) < 3:
        return "❌ prompt 太短"
    hits = comfy_client.blocked_words(prompt + " " + str(pixiv_query or ""))
    if hits:
        return "❌ 內容含未成年／學生相關字眼（%s），已拒絕。只畫明確成年嘅角色。" % "、".join(hits)
    m = str(mode or "auto").lower().replace("-", "_")
    if want == "r18" and m in ("auto", "qwen_edit", "z_image"):
        m = "sdxl"
    if _COMFY_PENDING >= COMFY_MAX_PENDING:
        return "❌ 畫圖隊列已滿（%d），遲啲再試。" % COMFY_MAX_PENDING
    sources = []
    if message_id:
        sources.append({"kind": "message", "value": str(message_id)})
    if url:
        sources.append({"kind": "url", "value": str(url)})
    for pid in [x for x in re.split(r"[\s,，、|]+", str(pixiv_id or "")) if x]:
        sources.append({"kind": "pixiv_id", "value": pid})
    for q in _split_queries(pixiv_query):
        sources.append({"kind": "pixiv_query", "value": q, "label": q})
    sources = sources[:COMFY_MAX_REFS]
    job_id = uuid.uuid4().hex[:8]
    _COMFY_JOBS[job_id] = {"state": "queued", "key": canonical}
    ahead = _COMFY_PENDING
    _COMFY_PENDING += 1
    comfy_client.record_job(job_id, state="queued", source="qq", key=canonical, mode=m, rating=want,
                            prompt=prompt[:200], refs=[s["kind"] + ":" + s["value"][:40] for s in sources])
    _COMFY_JOBS[job_id]["task"] = asyncio.create_task(
        _comfy_job(job_id, canonical, token, want, prompt, sources, m, aspect))
    desc = "、".join(("Pixiv 搜「%s」" % s["value"]) if s["kind"] == "pixiv_query" else
                    ("Pixiv #%s" % s["value"]) if s["kind"] == "pixiv_id" else "人設圖" for s in sources)
    return "✅ 已受理（job %s，前面 %d 張排隊；%s）。會先搵參考圖再畫，完成後自動發圖，可以先講一句「畫緊」。" % (
        job_id, ahead, desc or "純文字生圖")


if __name__ == "__main__":
    mcp.run(transport="stdio")
