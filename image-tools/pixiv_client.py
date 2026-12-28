"""Pixiv search / image download helpers for qq-media MCP.

Uses a locally stored refresh token (QQbridge/state/media-secrets.json) — never
reads or sends user passwords. The refresh token rotates on every auth(), so we
persist the new one.
"""
from __future__ import annotations

import io
import json
import random
import time
from pathlib import Path

import requests
from PIL import Image

import common

HERE = Path(__file__).resolve().parent
ALIAS_FILE = HERE / "tag_aliases.json"

USER_AGENT = "PixivIOSApp/7.13.3 (iOS 14.6; iPhone13,2)"
PIXIV_REFERER = "https://www.pixiv.net/"

# 有輕度性暗示的非 R-18 tag（用來令 R17 結果更貼題；不是硬性條件）。
SUGGESTIVE_TAGS = {
    "水着", "水着姿", "ビキニ", "下着", "パンツ", "おっぱい", "胸", "尻", "太もも", "太腿",
    "腋", "へそ", "裸足", "パンチラ", "着衣巨乳", "セクシー", "微エロ", "エッチ", "官能",
    "メイド", "バニーガール", "チャイナドレス", "競泳水着", "制服", "体操服", "濡れ",
    "誘惑", "おねだり", "密着", "接吻", "キス", "抱擁", "セクシーポーズ", "グラビア",
}

# 一律過濾未成年相關 tag（不分 rating）。
BLOCK_TAGS = {
    "loli", "lolita", "lolicon", "shota", "shotacon", "child", "children", "underage",
    "kids", "kindergarten", "elementary school", "小学校", "中学生", "高校生", "小学生",
    "女児", "男児", "幼女", "幼児", "ロリ", "ショタ", "ロリコン", "ショタコン",
    "こども", "児童", "小学生以下", "保育園", "幼稚園", "赤ちゃん", "乳児",
}
GORE_TAGS = {"r-18g", "guro", "グロ", "グロテスク", "リョナ", "ryona", "残酷", "猟奇"}


def _pixiv_secret():
    return (common.read_secrets().get("pixiv") or {})


def _save_refresh(refresh_token: str, user_id: str = ""):
    sec = common.read_secrets()
    p = sec.get("pixiv") or {}
    p["refreshToken"] = refresh_token
    if user_id:
        p["userId"] = str(user_id)
    p["updatedAt"] = int(time.time())
    sec["pixiv"] = p
    common.save_secrets(sec)


def new_api():
    from pixivpy3 import AppPixivAPI
    api = AppPixivAPI()
    try:
        api.set_accept_language("zh-tw")
    except Exception:
        pass
    return api


def login():
    """Return an authenticated AppPixivAPI; rotates + persists refresh token."""
    sec = _pixiv_secret()
    token = sec.get("refreshToken")
    if not token:
        raise RuntimeError("Pixiv 尚未登入。請管理員去控制台「圖片 / Pixiv」按「開始 Pixiv 登入」。")
    api = new_api()
    try:
        api.auth(refresh_token=token)
    except Exception as exc:
        raise RuntimeError("Pixiv 登入憑證失效或網絡錯誤：" + str(exc)[:250])
    new_rt = getattr(api, "refresh_token", None) or token
    uid = str(getattr(api, "user_id", "") or sec.get("userId") or "")
    _save_refresh(new_rt, uid)
    return api


def verify_token(token: str):
    """Refresh token check used by dashboard; persists the rotated token."""
    api = new_api()
    api.auth(refresh_token=token)
    uid = str(getattr(api, "user_id", "") or "")
    rt = getattr(api, "refresh_token", None) or token
    _save_refresh(rt, uid)
    sec = _pixiv_secret()
    return {"userId": uid or sec.get("userId") or "", "name": sec.get("name") or "", "verified": True}


def _alias_words(query: str):
    query = str(query or "").strip()
    if not query:
        return []
    words = [query]
    try:
        data = json.loads(ALIAS_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    # direct lookup, then simplified/traditional tolerant lookup
    candidates = [query, query.replace("•", "·"), query.replace("·", "•")]
    try:
        from opencc import OpenCC
        s = OpenCC("t2s").convert(query)
        t = OpenCC("s2t").convert(query)
        candidates += [s, t]
    except Exception:
        pass
    for cand in candidates:
        for key, aliases in data.items():
            if cand == key or cand.lower() == key.lower():
                if isinstance(aliases, str):
                    aliases = [aliases]
                words.extend(aliases)
    # dedupe preserve order
    return list(dict.fromkeys([w for w in words if w]))


def _illust_tags(it):
    tags = []
    for t in it.get("tags") or []:
        if isinstance(t, dict):
            for k in ("name", "translated_name"):
                v = t.get(k)
                if v:
                    tags.append(str(v))
        elif t:
            tags.append(str(t))
    extra = it.get("tag_list") or []
    if isinstance(extra, list):
        tags += [str(x) for x in extra if x]
    return tags


def _blocked(it):
    tags = [t.casefold() for t in _illust_tags(it)]
    for t in tags:
        for bad in BLOCK_TAGS:
            if bad.casefold() in t:
                return True
        for bad in GORE_TAGS:
            if bad.casefold() == t.strip() or bad.casefold() in t and ("g" == bad or "グロ" in t or "グロテスク" in t or "リョナ" in t or "猟奇" in t):
                return True
    return False


def _effective_x_restrict(it):
    xr = it.get("x_restrict")
    if xr is None:
        sanity = int(it.get("sanity_level") or 0)
        xr = 1 if sanity >= 6 else 0
    try:
        return int(xr)
    except Exception:
        return 0


def _acceptable(it, rating: str) -> bool:
    if not isinstance(it, dict):
        return False
    if it.get("illust_type") == "ugoira":
        return False
    if it.get("visible") is False or it.get("is_masked"):
        return False
    xr = _effective_x_restrict(it)
    if xr == 2:  # R-18G
        return False
    if _blocked(it):
        return False
    if rating == "r18":
        return xr == 1
    return xr == 0


def _norm(it, source_word=""):
    image_urls = it.get("image_urls") or {}
    meta = it.get("meta_single_page") or {}
    url = image_urls.get("large") or image_urls.get("medium") or meta.get("original_image_url") or ""
    try:
        page_count = int(it.get("page_count") or 0)
    except Exception:
        page_count = 0
    return {
        "id": str(it.get("id") or ""),
        "title": str(it.get("title") or ""),
        "author": str((it.get("user") or {}).get("name") or ""),
        "author_id": str((it.get("user") or {}).get("id") or ""),
        "url": str(url),
        "original": str(meta.get("original_image_url") or image_urls.get("large") or ""),
        "page": f"https://www.pixiv.net/artworks/{it.get('id')}",
        "page_count": page_count,
        "tags": _illust_tags(it)[:20],
        "bookmarks": int(it.get("total_bookmarks") or 0),
        "views": int(it.get("total_view") or 0),
        "x_restrict": _effective_x_restrict(it),
        "source_word": source_word,
    }


def _looks_suggestive(it):
    tags = {t.casefold() for t in _illust_tags(it)}
    return any(s.casefold() in tags for s in SUGGESTIVE_TAGS)


def search_candidates(query: str, rating: str = "r17", want: int = 30):
    api = login()
    words = _alias_words(query)
    seen = {}
    tried = []

    def collect(res, source_word):
        arr = []
        try:
            arr = list(getattr(res, "illusts", None) or [])
        except Exception:
            arr = []
        for it in arr:
            iid = str(it.get("id") or "")
            if not iid or iid in seen:
                continue
            if not _acceptable(it, rating):
                continue
            seen[iid] = _norm(it, source_word)

    if not words:
        mode = "day_r18" if rating == "r18" else "day"
        res = api.illust_ranking(mode=mode)
        collect(res, "")
        tried.append("ranking:" + mode)
    else:
        for w in words[:5]:
            try:
                res = api.search_illust(word=w, search_target="partial_match_for_tags", sort="date_desc")
                collect(res, w)
                tried.append(w)
            except Exception:
                continue
            if len(seen) >= want:
                break
        # R-18 有時要用 tag AND 搜尋；搵唔到就加 R-18 再試
        if len(seen) < 3 and rating == "r18":
            for w in words[:2]:
                try:
                    res = api.search_illust(word=w + " R-18", search_target="partial_match_for_tags", sort="date_desc")
                    collect(res, w + " R-18")
                except Exception:
                    continue
        # R17：Pixiv 一般向搜尋可能有很多正常圖；若太少可試加關鍵字，避免硬加鹹濕標籤
        if len(seen) < 2 and rating == "r17":
            for w in words[:2]:
                try:
                    res = api.search_illust(word=w + " イラスト", search_target="partial_match_for_tags", sort="date_desc")
                    collect(res, w + " イラスト")
                except Exception:
                    continue

    candidates = list(seen.values())
    if rating == "r17":
        # 先把有輕度性暗示 tag 的排在前面，其次人氣；保持隨機避免每次都同一張。
        candidates.sort(key=lambda c: (0 if any(s.casefold() in {t.casefold() for t in c.get("tags", [])} for s in SUGGESTIVE_TAGS) else 1,
                                        -(c["bookmarks"] + c["views"] / 20.0)))
    else:
        candidates.sort(key=lambda c: -(c["bookmarks"] + c["views"] / 20.0))
    pool = candidates[: max(12, min(len(candidates), 30))]
    if not pool:
        return [], tried
    random.shuffle(pool)
    return pool[:want], tried


def pick(query: str, rating: str, count: int = 1):
    pool, tried = search_candidates(query, rating, max(count * 6, 14))
    return pool[:count], tried


def _get(obj, key, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def illust_pages(candidate: dict, max_pages: int = 12):
    """Return one candidate per page of a Pixiv artwork (multi-page aware).

    Search/list results only carry the cover image; illust_detail() returns
    meta_pages with every page's original/large URL.  Raises RuntimeError
    when the detail call fails (caller decides how to report it).
    """
    iid = str(candidate.get("id") or "").strip()
    if not iid:
        return [dict(candidate, page_index=0, page_count=1)]
    try:
        api = login()
        detail = api.illust_detail(int(iid) if iid.isdigit() else iid)
    except Exception as exc:
        raise RuntimeError("攞唔到作品分頁資料：" + str(exc)[:200])
    illust = _get(detail, "illust") or _get(detail, "data")
    if not illust:
        raise RuntimeError("Pixiv 作品資料為空（id=%s）" % iid)
    meta_pages = _get(illust, "meta_pages") or []
    try:
        declared = int(_get(illust, "page_count") or 0)
    except Exception:
        declared = 0
    pages = []
    if meta_pages:
        total = max(declared, len(meta_pages))
        for idx, p in enumerate(meta_pages[:max_pages]):
            iu = _get(p, "image_urls") or {}
            original = _get(iu, "original") or _get(iu, "large") or candidate.get("original") or candidate.get("url") or ""
            large = _get(iu, "large") or _get(iu, "medium") or original
            pages.append(dict(candidate, original=str(original), url=str(large),
                              page_index=idx, page_count=total))
    else:
        meta_single = _get(illust, "meta_single_page") or {}
        iu = _get(illust, "image_urls") or {}
        original = (_get(meta_single, "original_image_url") or _get(iu, "original")
                    or candidate.get("original") or candidate.get("url") or "")
        large = _get(iu, "large") or _get(iu, "medium") or original
        pages.append(dict(candidate, original=str(original), url=str(large),
                          page_index=0, page_count=max(1, declared or 1)))
    return pages


def fetch_image(candidate: dict, max_side: int = 1280, max_bytes: int = 1_800_000):
    """Download Pixiv image, resize/compress to JPEG bytes suitable for QQ."""
    url = candidate.get("original") or candidate.get("url")
    if not url:
        raise RuntimeError("此作品沒有可下載的圖片 URL")
    headers = {"User-Agent": USER_AGENT, "Referer": PIXIV_REFERER}
    r = requests.get(url, headers=headers, timeout=30)
    if r.status_code != 200:
        r = requests.get(candidate.get("url") or url, headers=headers, timeout=30)
    r.raise_for_status()
    data = r.content
    if len(data) > 40 * 1024 * 1024:
        raise RuntimeError("圖片檔案太大")
    img = Image.open(io.BytesIO(data))
    img.load()
    if img.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        converted = img.convert("RGBA")
        bg.paste(converted, mask=converted.split()[-1])
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")
    if max(img.size) > max_side:
        ratio = max_side / max(img.size)
        img = img.resize((max(1, int(img.width * ratio)), max(1, int(img.height * ratio))), Image.Resampling.LANCZOS)
    for quality in (88, 82, 76, 70, 64, 58):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, optimize=True)
        if buf.tell() <= max_bytes:
            return buf.getvalue(), "image/jpeg"
    raise RuntimeError("壓縮後仍超過大小上限")
