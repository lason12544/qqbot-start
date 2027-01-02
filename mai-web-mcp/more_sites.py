# -*- coding: utf-8 -*-
"""額外資料庫：promilia.wiki（藍色星原：旅謠）、everness.info（異環）、sp.everness.info（Silver Palace）、ww.nanoka.cc（鳴潮）。

全部都是查詢當下向公開站台取資料，不內嵌、不訓練；只做瀏覽器會做的公開 GET/GraphQL 查詢。
這個模組由 original/plugin.py 的 lookup() 呼叫，會自行用 import plugin 取得 to_simp / fuzzy 工具
（放在函式內避免循環 import）。
"""
from __future__ import annotations

import asyncio
import gzip
import html as _html
import json
import re
import time
from urllib.parse import unquote, urlparse

import aiohttp
from bs4 import BeautifulSoup

UA = "MaiBotWebReader/1.0 (local database lookup; on-demand)"
_ACCEPT = "*/*"

# host -> short key
DATABASE_HOSTS = {
    "promilia.wiki": "promilia",
    "www.promilia.wiki": "promilia",
    "everness.info": "everness",
    "www.everness.info": "everness",
    "sp.everness.info": "sp",
    "ww.nanoka.cc": "ww",
    "www.nanoka.cc": "ww",
}

# 遊戲名稱（呼叫前 server/plugin 會先 t2s，所以這裡用簡體 + 英文小寫）
OTHER_GAME_ALIASES = {
    "promilia": {
        "蓝色星原", "蓝色星原：旅谣", "蓝色星原:旅谣", "蓝原", "蓝色星原旅谣",
        "星原档案室", "promilia", "azur promilia", "azurpromilia", "star原",
    },
    "everness": {
        "异环", "異環", "nte", "neverness to everness", "neverness", "everness", "everness database",
    },
    "sp": {
        "sp", "s p", "silver palace", "silverpalace", "silver palace database", "sp everness",
        "sp.everness.info",
    },
    "ww": {
        "鸣潮", "ww", "wuthering waves", "wutheringwaves", "wuwa", "鸣潮数据库", "鸣潮资料库",
        "nanoka ww", "ww.nanoka.cc",
    },
}

_PROMILIA_BASE = "https://promilia.wiki"
_EVERNESS_LIST_URL = "https://api.everness.info/data/main/zh-Hant/espers.json"
_EVERNESS_URL = "https://everness.info"
_SP_GQL = "https://sp.everness.info/api/graphql"
_SP_LIST_QUERY = (
    "query GetCharacterList($locale: String!) {"
    "  characters(locale: $locale) { id name rarityLabel elementName tagName }"
    "}"
)
_SP_CHARACTER_QUERY = (
    "query GetCharacter($id: ID!, $locale: String!) {"
    "  character(id: $id, locale: $locale) {"
    "    id name rarityLabel elementName elementDesc tagName tagDesc identityName birthday"
    "    stats { name values bShowPercent }"
    "    bio { description likes dislikes skills impressions intel { title content } }"
    "    abilities { type typeName name briefIntro intro }"
    "  }"
    "}"
)
_WW_SITE = "https://ww.nanoka.cc"
_WW_STATIC = "https://static.nanoka.cc"
_WW_MANIFEST_URL = _WW_STATIC + "/manifest.json"
_WW_ELEMENTS = {0: "物理", 1: "冷凝", 2: "热熔", 3: "导电", 4: "气动", 5: "衍射", 6: "湮灭"}
_WW_WEAPON_TYPES = {1: "长刃", 2: "迅刀", 3: "佩枪", 4: "臂铠", 5: "音感仪"}
_WW_INTENSITY = {0: "轻波级", 1: "巨浪级", 2: "怒涛级", 3: "海啸级"}
_WW_CATEGORY_LABELS = {
    "character": "角色", "weapon": "武器", "echo": "声骸", "monster": "怪物",
    "sonata": "合鸣套装", "item": "道具", "achievement": "成就",
}
_WW_CATEGORY_HINTS = {
    "角色": "character", "共鸣者": "character", "人物": "character", "character": "character",
    "武器": "weapon", "武器图鉴": "weapon", "weapon": "weapon",
    "声骸": "echo", "聲骸": "echo", "echo": "echo",
    "怪物": "monster", "敌人": "monster", "首领": "monster", "monster": "monster",
    "道具": "item", "物品": "item", "材料": "item", "item": "item",
    "成就": "achievement", "成就列表": "achievement", "achievement": "achievement",
    "合鸣": "sonata", "合鸣套装": "sonata", "声骸套装": "sonata", "套装": "sonata", "sonata": "sonata",
    "攻略": "overview", "图鉴": "overview", "首页": "overview", "概览": "overview", "overview": "overview",
}

_CACHE: dict[str, tuple[float, object]] = {}
_CACHE_TTL = 1800


def _cache_get(key):
    item = _CACHE.get(key)
    if item and time.monotonic() < item[0]:
        return item[1]
    return None


def _cache_set(key, value, ttl=_CACHE_TTL):
    _CACHE[key] = (time.monotonic() + ttl, value)
    return value


def _pl():
    import plugin
    return plugin


def _fold(text):
    return _pl()._fold(text)


def _clean(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "\n".join(x for x in (_clean(v) for v in value) if x)
    if isinstance(value, dict):
        return _clean(value.get("desc") or value.get("description") or value.get("content") or "")
    text = _html.unescape(str(value))
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()


def _flat(value) -> str:
    return " ".join(_clean(value).split())


def _join_names(items) -> str:
    names = []
    for item in items or []:
        if isinstance(item, dict):
            name = item.get("name") or item.get("title")
        else:
            name = str(item)
        if name:
            names.append(_flat(name))
    return "、".join(dict.fromkeys(names))


def _key_from_url(url: str):
    try:
        p = urlparse(url.strip())
    except Exception:
        return None, None
    if p.scheme not in ("http", "https"):
        return None, None
    host = (p.hostname or "").lower()
    return DATABASE_HOSTS.get(host), p


def is_database_url(url: str) -> bool:
    return _key_from_url(url)[0] is not None


def is_other_game(game: str) -> bool:
    key, _ = _other_game_key(game)
    return key is not None


def _other_game_key(game: str):
    g = _pl().to_simp(str(game or "")).strip().lower()
    for key, aliases in OTHER_GAME_ALIASES.items():
        if g in aliases:
            return key, g
    # 也接受前後有空白 / 全形空白
    g2 = re.sub(r"\s+", " ", g)
    for key, aliases in OTHER_GAME_ALIASES.items():
        if g2 in aliases:
            return key, g2
    return None, g


# ───────────────────────────── HTTP helpers ─────────────────────────────

async def _fetch_bytes(url: str, timeout: float = 30.0) -> bytes:
    last = None
    for attempt in range(2):
        try:
            return await _fetch_bytes_once(url, timeout=timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # timeout / DNS / 5xx 都重試一次（新連線）
            last = exc
            if attempt == 0:
                await asyncio.sleep(0.5)
    raise last


async def _fetch_bytes_once(url: str, timeout: float = 30.0) -> bytes:
    headers = {"User-Agent": UA, "Accept": _ACCEPT}
    timeout_cfg = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(timeout=timeout_cfg, headers=headers, trust_env=False) as session:
        async with session.get(url, allow_redirects=True) as response:
            data = await response.read()
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status}：{url}")
            # promilia 的 .json.gz 是 Content-Type: application/gzip，aiohttp 不會自動解
            if data[:2] == b"\x1f\x8b":
                data = gzip.decompress(data)
            return data


async def _fetch_json(url: str, timeout: float = 30.0):
    data = await _fetch_bytes(url, timeout=timeout)
    return json.loads(data.decode("utf-8-sig", "replace"))


async def _post_json(url: str, payload: dict, timeout: float = 30.0):
    last = None
    for attempt in range(2):
        try:
            return await _post_json_once(url, payload, timeout=timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            last = exc
            if attempt == 0:
                await asyncio.sleep(0.5)
    raise last


async def _post_json_once(url: str, payload: dict, timeout: float = 30.0):
    headers = {"User-Agent": UA, "Accept": "application/json", "Content-Type": "application/json"}
    timeout_cfg = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(timeout=timeout_cfg, headers=headers, trust_env=False) as session:
        async with session.post(url, json=payload, allow_redirects=True) as response:
            data = await response.read()
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status}：{url}")
            try:
                return json.loads(data.decode("utf-8-sig", "replace"))
            except Exception as exc:
                raise RuntimeError("回應不是 JSON") from exc


# ───────────────────────────── 共用模糊匹配 / 排版 ─────────────────────────────

def _pick_candidate(rows, query):
    """rows: [(id, name), ...]；回傳 (row | None, matched_kind)。

    matched_kind: "exact" / "id" / "sub" / "fuzzy"。
    """
    plugin = _pl()
    q = str(query or "").strip()
    if not q:
        return None, "exact"
    qfold = plugin._fold(q)
    for row in rows:
        if str(row[0]) == q:
            return row, "id"
    for row in rows:
        if plugin._fold(row[1]) == qfold:
            return row, "exact"
    for row in rows:
        name_fold = plugin._fold(row[1])
        if qfold and (qfold in name_fold or name_fold in qfold):
            return row, "sub"
    fuzzy = plugin._fuzzy_matches(rows, q, name_of=lambda r: r[1])
    if fuzzy:
        return fuzzy[0], "fuzzy"
    # 有時 user 打了「早霧 技能」之類，逐個 token 再試（>=2 字）
    for token in re.split(r"\s+", str(query or "").strip()):
        token = token.strip()
        if len(token) >= 2 and token != q:
            fuzzy = plugin._fuzzy_matches(rows, token, name_of=lambda r: r[1])
            if fuzzy:
                return fuzzy[0], "fuzzy"
    return None, "none"


def _suggest(rows, query, max_n=8):
    plugin = _pl()
    scored = []
    for row in rows:
        sc = plugin._text_score(plugin._fold(query), plugin._fold(row[1]))
        scored.append((sc, row[1]))
    scored.sort(key=lambda x: (-x[0], len(x[1])))
    return "、".join(name for _, name in scored[:max_n] if name)


def _finish(lines, focus: str, limit: int) -> str:
    """依 focus 篩 lines；沒有命中就回傳完整（按 limit 截斷）。"""
    clean_lines = [str(line).strip() for line in lines if str(line or "").strip()]
    text = "\n".join(clean_lines)
    try:
        limit = max(400, int(limit or 3200))
    except Exception:
        limit = 3200
    f = str(focus or "").strip()
    if f:
        # 資料可能是繁體（Everness 的 zh-Hant、SP 的 zhtw）或簡體（promilia）；
        # 用 plugin._fold 同時做 t2s + 去空白標點，focus 兩邊都吃得下。
        ff = _pl()._fold(f)
        hits = [line for line in clean_lines if ff and ff in _pl()._fold(line)]
        if hits:
            head = [clean_lines[0]] if clean_lines else []
            selected = head + hits
            text = "\n".join(dict.fromkeys(selected))
            # focus 命中時 retained
            return text if len(text) <= limit else text[:limit].rstrip() + "…"
    if len(text) > limit:
        return text[:limit].rstrip() + "…"
    return text


def _match_note(name: str, query: str, kind: str) -> str:
    if kind == "fuzzy" or (kind == "sub" and _fold_simple(query) != _fold_simple(name)):
        return f"（已匹配：「{query}」→「{name}」）"
    return ""


def _fold_simple(s):
    return _pl()._fold(s)


def _focus_for_site(key: str, focus: str) -> str:
    """各站對終極技的叫法不同：NTE「終結技」、SP「絕技」、星原「星決技」。"""
    f = str(focus or "").strip()
    if not f:
        return f
    low = _pl().to_simp(f).lower()
    if low in ("大招", "大絕", "大绝", "q技能", "q技", "終極技", "终极技"):
        # Everness 的儀表板把終極技叫「極軌終結」，用「終結」才命中。
        return {"everness": "终结", "sp": "绝技", "promilia": "星决技", "ww": "共鸣解放"}.get(key, f)
    if low in ("终结技", "終結技"):
        return {"everness": "终结", "sp": "绝技", "promilia": "星决技", "ww": "共鸣解放"}.get(key, f)
    return f


def _split_category_hint(query: str, hints: dict):
    """「武器 霧切」「活動 花會」→ (kind, rest, label)；沒有前綴則 (None, q, None)。"""
    q = _pl().to_simp(str(query or "")).strip()
    for label in sorted(hints, key=len, reverse=True):
        if q == label:
            return hints[label], "", label
        if q.startswith(label) and len(q) > len(label) and q[len(label)] in " \u3000:：":
            return hints[label], q[len(label) + 1:].strip(), label
    return None, q, None


# ───────────────────────────── promilia.wiki ─────────────────────────────

async def _promilia_index():
    cached = _cache_get("promilia:index")
    if cached:
        return cached
    raw = await _fetch_bytes(_PROMILIA_BASE + "/hero")
    soup = BeautifulSoup(raw.decode("utf-8", "replace"), "html.parser")
    rows = []
    seen = set()
    for a in soup.find_all("a", href=True):
        m = re.search(r"(?:^|/)hero/(\d+)/?$", a.get("href") or "")
        if not m:
            continue
        hid = m.group(1)
        if hid in seen:
            continue
        h2 = a.find("h2") or a.find(["h3", "h4"])
        if h2 is not None:
            name = h2.get_text(" ", strip=True)
        else:
            name = a.get_text(" ", strip=True)
            # 把前面可能出現的「寒 4★」去掉：取最長的中文段
            m2 = re.search(r"[\u4e00-\u9fff「」·]{2,}", name)
            if m2:
                name = m2.group(0)
        if name:
            seen.add(hid)
            rows.append((hid, name))
    if not rows:
        raise RuntimeError("promilia.wiki 角色列表解析失敗")
    return _cache_set("promilia:index", rows)


async def _promilia_detail(hid: str):
    key = "promilia:detail:" + str(hid)
    cached = _cache_get(key)
    if cached:
        return cached
    page_url = f"{_PROMILIA_BASE}/hero/{hid}"
    raw = await _fetch_bytes(page_url)
    text = raw.decode("utf-8", "replace")
    m = re.search(r'/assets/json/[0-9a-zA-Z_./-]+\.json\.gz', text)
    if not m:
        m = re.search(r'https://promilia\.wiki/assets/json/[0-9a-zA-Z_./-]+\.json\.gz', text)
        data_rel = m.group(0) if m else None
    else:
        data_rel = _PROMILIA_BASE + m.group(0)
    if not data_rel:
        raise RuntimeError("promilia.wiki 找不到該角色的資料 json")
    data = await _fetch_json(data_rel)
    if not isinstance(data, dict):
        raise RuntimeError("promilia.wiki 資料格式不符")
    return _cache_set(key, data)


def _promilia_lines(j: dict):
    plugin = _pl()
    title = _flat(j.get("title") or j.get("id") or "?")
    lines = [f"【蓝色星原：旅谣 · {title}】"]
    sub = _flat(j.get("subtitle") or "")
    if sub:
        lines.append("定位：" + sub)
    if j.get("summary"):
        lines.append("简介：" + _flat(j.get("summary")))
    if j.get("body"):
        lines.append("介绍：" + _flat(j.get("body")))
    attrs = []
    for a in j.get("attributes") or []:
        if isinstance(a, dict) and a.get("label"):
            attrs.append(f"{_flat(a.get('label'))}：{_flat(a.get('value'))}")
    if attrs:
        lines.append("资料：" + "；".join(attrs))
    tags = [str(t) for t in (j.get("tags") or []) if t]
    if tags:
        lines.append("标签：" + "、".join(tags))
    for s in j.get("skills") or []:
        if not isinstance(s, dict):
            continue
        kind = _flat(s.get("kind") or "技能")
        nm = _flat(s.get("title") or "")
        body = _clean(s.get("body") or "")
        if not body:
            levels = s.get("levels") or []
            if levels and isinstance(levels[0], dict):
                body = _clean(levels[0].get("description") or "")
        if body:
            lines.append(f"技能·{kind}「{nm}」：" + _flat(body))
    for st in j.get("stories") or []:
        if not isinstance(st, dict):
            continue
        nm = _flat(st.get("title") or "")
        body = _clean(st.get("body") or "")
        if body:
            lines.append(f"角色故事「{nm}」：" + _flat(body))
    # 语音不逐条塞（每角色幾百條）；留個數量讓人知道有這資料。
    voices = j.get("voices") or []
    if voices:
        total = sum(len(v.get("lines") or []) for v in voices if isinstance(v, dict))
        if total:
            lines.append(f"（另有 {total} 條語音台詞，未展開）")
    use = "（下方為技能／故事等原文摘錄，完整數值以原站為準）"
    lines.append("来源：星原档案室 " + _PROMILIA_BASE + f"/hero/{j.get('id', '')}")
    lines.append(use)
    return lines


_PROMILIA_MODULES = {
    "hero": ("角色", "/content/v2/catalogs/hero.json.gz"),
    "pet": ("奇波", "/content/v2/catalogs/pet.json.gz"),
    "equipment": ("装备", "/content/v2/catalogs/equipment.json.gz"),
    "soulessence": ("灵子", "/content/v2/catalogs/soulessence.json.gz"),
    "items": ("物品", "/content/v2/catalogs/items.json.gz"),
    "food": ("料理", "/content/v2/catalogs/food.json.gz"),
    "achievement": ("成就", "/content/v2/catalogs/achievement.json.gz"),
    "home": ("家园", "/content/v2/catalogs/home.json.gz"),
    "reading": ("阅读物", "/content/v2/catalogs/reading.json.gz"),
    "dungeon": ("副本", "/content/v2/catalogs/dungeon.json.gz"),
    "abyss": ("日渡尘影", "/content/v2/catalogs/abyss.json.gz"),
    "kiboduel": ("奇波对决", "/content/v2/catalogs/kiboduel.json.gz"),
    "guide": ("教程", "/content/v2/catalogs/guide.json.gz"),
    "task": ("剧情与任务", "/content/v2/catalogs/task.json.gz"),
    "enemy": ("敌人", "/content/v2/catalogs/enemy.json.gz"),
    "vehicle": ("载具", "/content/v2/catalogs/vehicle.json.gz"),
    "events": ("公测活动", ""),
}
_PROMILIA_HINTS = {
    "角色": "hero", "hero": "hero",
    "奇波": "pet", "宠物": "pet", "pet": "pet",
    "装备": "equipment", "裝備": "equipment", "武器": "equipment", "防具": "equipment", "equipment": "equipment",
    "灵子": "soulessence", "靈子": "soulessence", "soulessence": "soulessence",
    "物品": "items", "道具": "items", "items": "items",
    "料理": "food", "食物": "food", "food": "food",
    "成就": "achievement", "achievement": "achievement",
    "家园": "home", "家園": "home", "home": "home",
    "阅读物": "reading", "閱讀物": "reading", "读物": "reading", "reading": "reading",
    "副本": "dungeon", "dungeon": "dungeon",
    "日渡尘影": "abyss", "日渡塵影": "abyss", "abyss": "abyss",
    "奇波对决": "kiboduel", "奇波對決": "kiboduel",
    "教程": "guide", "指南": "guide", "guide": "guide",
    "剧情": "task", "劇情": "task", "任务": "task", "劇情與任務": "task", "task": "task",
    "敌人": "enemy", "敵人": "enemy", "怪物": "enemy", "enemy": "enemy",
    "载具": "vehicle", "載具": "vehicle", "vehicle": "vehicle",
    "活动": "events", "活動": "events", "公测活动": "events", "公測活動": "events", "events": "events",
}


async def _promilia_catalog(module: str):
    if module == "events":
        return await _promilia_events_data()
    cached = _cache_get("promilia:catalog:" + module)
    if cached is not None:
        return cached
    rel = _PROMILIA_MODULES[module][1]
    raw = await _fetch_json(_PROMILIA_BASE + rel, timeout=45)
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        items = raw.get("items")
        if not isinstance(items, list):
            items = raw.get("entries") or raw.get("rows") or []
    else:
        items = []
    if not isinstance(items, list):
        items = []
    return _cache_set("promilia:catalog:" + module, items)


def _promilia_item_name(item):
    return _flat((item or {}).get("title") or (item or {}).get("name") or (item or {}).get("id") or "")


def _promilia_rows(module, items):
    out = []
    for x in items or []:
        if isinstance(x, dict) and x.get("id") is not None:
            out.append((str(x.get("id")), _promilia_item_name(x)))
    return out


async def _promilia_catalog_detail(module: str, item: dict):
    """非角色分類的 detailUrl（清單已帶 attributes 的 modules 可免）。"""
    rel = item.get("detailUrl")
    if not rel:
        return None
    key = "promilia:itemdetail:%s:%s" % (module, item.get("id"))
    cached = _cache_get(key)
    if cached is not None:
        return cached
    try:
        detail = await _fetch_json(rel if rel.startswith("http") else _PROMILIA_BASE + rel, timeout=30)
    except Exception:
        return None
    if not isinstance(detail, dict):
        return None
    return _cache_set(key, detail)


def _promilia_item_lines(module: str, item: dict, detail=None):
    label = _PROMILIA_MODULES.get(module, (module, ""))[0]
    name = _promilia_item_name(item) or "?"
    lines = [f"【蓝色星原：旅谣 · {label} · {name}】"]
    sub = _flat(item.get("subtitle") or "")
    if sub:
        lines.append("副标题：" + sub)
    cat = _flat(item.get("category") or "")
    if cat:
        lines.append("分类：" + cat)
    sm = _flat(item.get("summary") or "")
    if sm:
        lines.append("简介：" + sm)
    body = _flat(item.get("body") or "")
    if body and body != sm:
        lines.append("介绍：" + body)
    tags = _join_names(item.get("tags") or [])
    if tags:
        lines.append("标签：" + tags)
    facets = item.get("facets")
    if isinstance(facets, dict):
        bits = []
        for k, v in facets.items():
            if isinstance(v, list):
                v = "、".join(str(x) for x in v if x)
            if v:
                bits.append(f"{k}：{v}")
        if bits:
            lines.append("筛选：" + "；".join(bits))
    attrs = (detail or {}).get("attributes") or item.get("attributes") or []
    bits = []
    for a in attrs:
        if isinstance(a, dict) and (a.get("label") or a.get("name")):
            bits.append(f"{_flat(a.get('label') or a.get('name'))}：{_flat(a.get('value') or a.get('desc') or '')}")
    if bits:
        lines.append("资料：" + "；".join(bits))
    for rel in (detail or {}).get("relations") or []:
        if isinstance(rel, dict) and rel.get("relation") and rel.get("target"):
            lines.append(f"{_flat(rel.get('relation'))}：{_flat(rel.get('target'))}")
    href = item.get("href") or (f"/{module}/{item.get('id')}" if item.get("id") else "")
    if href and str(href).startswith("/"):
        lines.append("来源：星原档案室 " + _PROMILIA_BASE + str(href))
    return lines


async def _promilia_render(module: str, item: dict, query: str, mk: str, focus: str, limit: int):
    if module == "hero":
        data = await _promilia_detail(str(item.get("id")))
        lines = _promilia_lines(data)
    else:
        detail = await _promilia_catalog_detail(module, item)
        lines = _promilia_item_lines(module, item, detail)
    note = _match_note(_promilia_item_name(item), query, mk)
    if note:
        lines.insert(1, note)
    return _finish(lines, focus, limit)


def _promilia_module_overview(module: str, items, limit: int):
    label = _PROMILIA_MODULES.get(module, (module, ""))[0]
    rows = _promilia_rows(module, items)
    lines = [f"【蓝色星原：旅谣 · {label}列表】共 {len(rows)} 项"]
    if len(rows) > 100:
        lines.append("、".join(name for _, name in rows[:100]) + "\n…（還有很多，請輸入名稱查單項）")
    else:
        lines.append("、".join(name for _, name in rows))
    lines.append(f"提示：可用「{label} 名稱」查詳情。")
    return _finish(lines, "", limit)


async def _promilia_events_data():
    cached = _cache_get("promilia:events")
    if cached is not None:
        return cached
    raw = await _fetch_bytes(_PROMILIA_BASE + "/events", timeout=45)
    soup = BeautifulSoup(raw.decode("utf-8", "replace"), "html.parser")
    out = []
    for article in soup.find_all("article"):
        classes = " ".join(article.get("class") or [])
        if "events_card" not in classes:
            continue
        h = article.find(["h2", "h3"])
        title = " ".join(h.get_text(" ", strip=True).split()) if h else ""
        text = " ".join(article.get_text(" ", strip=True).split())
        if title and text:
            out.append((title, text))
    if not out:
        raise RuntimeError("promilia.wiki 活動頁解析失敗")
    return _cache_set("promilia:events", out)


async def _promilia_events_lookup(q: str, focus: str, limit: int) -> str:
    plugin = _pl()
    events = await _promilia_events_data()
    q = str(q or "").strip()
    if not q:
        lines = [f"【蓝色星原：旅谣 · 公测活动】共 {len(events)} 项"]
        lines += ["· " + title for title, _ in events]
        lines.append("提示：用「活动 名字」查單項詳情；例：活動 花會緣結之約。")
        return _finish(lines, focus, limit)
    rows = [(str(i), title) for i, (title, _) in enumerate(events)]
    row, mk = _pick_candidate(rows, q)
    if not row:
        # 內容關鍵字（例如「奇波巢穴」只出現在內文沒在標題）
        qf = _pl()._fold(q)
        hit = next((i for i, (_, text) in enumerate(events) if qf and qf in _pl()._fold(text)), None)
        if hit is None:
            raise plugin.LookupFailure("星原档案室活動頁找不到「%s」。可輸入「活動」看活動列表。" % q)
        row, mk = rows[hit], "sub"
    title, text = events[int(row[0])]
    lines = [f"【蓝色星原：旅谣 · 活动 · {title}】", text,
             "来源：星原档案室 " + _PROMILIA_BASE + "/events"]
    note = _match_note(title, q, mk)
    if note:
        lines.insert(1, note)
    return _finish(lines, focus, limit)


async def _promilia_global_search(q: str):
    plugin = _pl()
    modules = [m for m in _PROMILIA_MODULES if m != "events"]
    results = await asyncio.gather(*[_promilia_catalog(m) for m in modules], return_exceptions=True)
    qf = _fold(q)
    cands = []
    for idx, (mod, items) in enumerate(zip(modules, results)):
        if isinstance(items, Exception):
            continue
        rows = _promilia_rows(mod, items)
        row, mk = _pick_candidate(rows, q)
        if not row:
            continue
        sc = plugin._text_score(qf, _fold(row[1]))
        if mk in ("exact", "id"):
            sc = 100.0
        elif mk == "sub":
            sc = max(sc, 94.0)
        item = next((x for x in items if str(x.get("id")) == row[0]), None)
        if item is not None:
            cands.append((sc, idx, mod, item, row, mk))
    if not cands:
        raise plugin.LookupFailure(
            "星原档案室找不到「%s」。可用類別前綴：角色／奇波／裝備（武器）／靈子／物品（道具）／料理／成就／家園／副本／敵人／載具／活動。"
            % q
        )
    cands.sort(key=lambda x: (-x[0], x[1]))
    _, _, mod, item, row, mk = cands[0]
    return mod, item, row, mk


async def lookup_promilia(query: str, focus: str = "", limit: int = 6000) -> str:
    plugin = _pl()
    q = str(query or "").strip()
    if not q:
        raise plugin.LookupFailure("請輸入要查的詞條名，或輸入「活動」「角色」「武器」等類別。")
    hint, rest, label = _split_category_hint(q, _PROMILIA_HINTS)
    if hint == "events":
        return await _promilia_events_lookup(rest, focus, limit)
    if hint:
        items = await _promilia_catalog(hint)
        if label == "武器":
            items = [x for x in items if _flat(x.get("category")) == "武器"]
        if not rest:
            return _promilia_module_overview(hint, items, limit)
        rows = _promilia_rows(hint, items)
        row, mk = _pick_candidate(rows, rest)
        if not row:
            raise plugin.LookupFailure("星原档案室找不到「%s」。相近：%s" % (rest, _suggest(rows, rest)))
        item = next((x for x in items if str(x.get("id")) == row[0]), None)
        return await _promilia_render(hint, item, rest, mk, focus, limit)
    # 無類別前綴：先快速試角色，命中就唔使載入全部 catalog
    hero_items = await _promilia_catalog("hero")
    hero_rows = _promilia_rows("hero", hero_items)
    hr, hmk = _pick_candidate(hero_rows, q)
    if hr and hmk in ("exact", "id"):
        hit = next((x for x in hero_items if str(x.get("id")) == hr[0]), None)
        return await _promilia_render("hero", hit, q, hmk, focus, limit)
    try:
        mod, item, row, mk = await _promilia_global_search(q)
        return await _promilia_render(mod, item, q, mk, focus, limit)
    except plugin.LookupFailure:
        # catalog 沒有名字：可能係活動標題
        try:
            return await _promilia_events_lookup(q, focus, limit)
        except plugin.LookupFailure:
            raise plugin.LookupFailure(
                "星原档案室找不到「%s」。可輸入類別（角色／奇波／裝備／靈子／物品／料理／成就／家園／副本／敵人／載具／活動）或完整名稱。"
                % q
            )


def _promilia_url(url: str):
    p = urlparse(url)
    seg = [unquote(s) for s in p.path.split("/") if s]
    if seg and seg[0] in ("zh-Hant", "zh-Hans", "zh", "en", "ja", "ko"):
        seg = seg[1:]
    if not seg:
        return ("hero-list", None)
    if seg[0] == "events":
        return ("events", None)
    if seg[0] in _PROMILIA_MODULES:
        if len(seg) >= 2 and seg[1]:
            return (seg[0], seg[1])
        return (seg[0] + "-list", None)
    return ("unknown", None)


async def promilia_url_lookup(url: str, focus: str = "", limit: int = 6000) -> str:
    plugin = _pl()
    kind, ident = _promilia_url(url)
    if kind == "events":
        return await _promilia_events_lookup("", focus, limit)
    if kind == "hero":
        data = await _promilia_detail(ident)
        return _finish(_promilia_lines(data), focus, limit)
    if kind.endswith("-list"):
        base = kind[:-5]
        if base == "hero":
            rows = await _promilia_index()
            text = "星原档案室 · 角色列表（%d）\n" % len(rows) + "、".join(name for _, name in rows)
            text += "\n提示：貼 /hero/<id> 角色頁或直接使用上方查詢（遊戲選「藍色星原：旅謠」）。"
            return _finish(text.splitlines(), focus, limit)
        items = await _promilia_catalog(base)
        return _promilia_module_overview(base, items, limit)
    if kind in _PROMILIA_MODULES:
        items = await _promilia_catalog(kind)
        item = next((x for x in items if str(x.get("id")) == str(ident)), None)
        if item is None:
            raise plugin.LookupFailure(f"星原档案室找不到 {kind} id：{ident}")
        return await _promilia_render(kind, item, _promilia_item_name(item), "exact", focus, limit)
    raise plugin.LookupFailure(
        "已偵測到 promilia.wiki。支援 /hero/<id>、/equipment/<id>、/items/<id>、/pet/<id> 等明細頁，"
        "也可貼 /equipment、/items、/pet、/events 等列表頁。例：https://promilia.wiki/hero/101003"
    )


# ───────────────────────────── everness.info ─────────────────────────────

_EVERNESS_KINDS = ("espers", "arcs", "items", "events", "achievements")
_EVERNESS_KIND_LABELS = {
    "espers": "異能者", "arcs": "弧盤", "items": "道具", "events": "活動", "achievements": "成就",
}
_EVERNESS_HINTS = {
    "角色": "espers", "异能者": "espers", "異能者": "espers", "espers": "espers",
    "弧盘": "arcs", "弧盤": "arcs", "武器": "arcs", "arcs": "arcs",
    "道具": "items", "物品": "items", "items": "items",
    "活动": "events", "活動": "events", "events": "events",
    "成就": "achievements", "achievements": "achievements",
}


async def _everness_raw(kind: str):
    cached = _cache_get("everness:raw:" + kind)
    if cached is not None:
        return cached
    rows = await _fetch_json(f"https://api.everness.info/data/main/zh-Hant/{kind}.json", timeout=45)
    if not isinstance(rows, (list, dict)):
        raise RuntimeError("everness.info 資料格式不符：" + kind)
    return _cache_set("everness:raw:" + kind, rows)


async def _everness_list():
    return await _everness_raw("espers")


def _everness_kind_rows(kind: str, data):
    """回傳 [(id, name), ...]（成就用貓內部 id）。"""
    out = []
    if kind == "achievements":
        for cat in data or []:
            if not isinstance(cat, dict):
                continue
            for a in cat.get("achievements") or []:
                if isinstance(a, dict):
                    aid = str(a.get("id") or a.get("name") or "")
                    if aid:
                        out.append((aid, _flat(a.get("name") or aid)))
        return out
    if kind == "events":
        for e in data or []:
            if isinstance(e, dict):
                eid = str(e.get("id") or "")
                if eid:
                    out.append((eid, _flat(e.get("name") or eid)))
        return out
    for c in data or []:
        if isinstance(c, dict) and c.get("id") is not None:
            out.append((str(c.get("id")), _flat(c.get("name") or c.get("id"))))
    return out


def _everness_date_text(d):
    if isinstance(d, dict):
        return " ".join(x for x in (str(d.get("date") or ""), str(d.get("time") or "")) if x)
    return _flat(d or "")


def _everness_date_sort(d):
    if not isinstance(d, dict):
        return "99999999"
    bits = str(d.get("date") or "").split(".")
    if len(bits) == 3:
        return bits[2] + bits[1].zfill(2) + bits[0].zfill(2)
    return "99999999"


def _everness_event_lines(e: dict):
    name = _flat(e.get("name") or e.get("id"))
    lines = [f"【异环 · 活动 · {name}】"]
    if e.get("type"):
        lines.append("类型：" + _flat(e.get("type")))
    start, end = _everness_date_text(e.get("start")), _everness_date_text(e.get("end"))
    if start or end:
        lines.append("时间：" + (start or "?") + " → " + (end or "?"))
    if e.get("description"):
        lines.append("说明：" + _flat(e.get("description")))
    rules = e.get("rewards") or {}
    if isinstance(rules, dict):
        bits = []
        for k, label in (("char", "角色"), ("arc", "弧盘"), ("item", "道具"), ("skin", "时裝")):
            vals = rules.get(k) or []
            if vals:
                bits.append(label + "：" + "、".join(str(x) for x in vals))
        if bits:
            lines.append("奖励：" + "；".join(bits))
    lines.append("来源：Everness Database " + _EVERNESS_URL + "/zh-Hant/events")
    return lines


def _everness_event_overview(events, limit):
    ordered = sorted([e for e in events or [] if isinstance(e, dict)], key=lambda e: _everness_date_sort(e.get("start")))
    lines = [f"【异环 · 活动列表】共 {len(ordered)} 项"]
    for e in ordered:
        nm = _flat(e.get("name") or e.get("id"))
        lines.append(f"· {nm}｜{_everness_date_text(e.get('start'))} → {_everness_date_text(e.get('end'))}")
    lines.append("提示：用活动名再查详情，例如「异环 活动 王牌一代目」。")
    return _finish(lines, "", min(int(limit or 6000), 30000))


def _everness_arc_lines(a: dict):
    name = _flat(a.get("name") or a.get("id"))
    lines = [f"【异环 · 弧盘 · {name}】"]
    if a.get("quality"):
        lines.append("品质：" + _flat(a.get("quality")))
    if a.get("desc"):
        lines.append("描述：" + _flat(a.get("desc")))
    if a.get("context") and _flat(a.get("context")) != _flat(a.get("desc")):
        lines.append("简介：" + _flat(a.get("context")))
    stats = a.get("stats") or []
    bit = []
    for st in stats:
        if not isinstance(st, dict):
            continue
        vals = st.get("values") or []
        tail = ""
        if vals:
            tail = " " + str(vals[-1]) + ("%" if st.get("bIsPercent") else "")
        if st.get("name"):
            bit.append(_flat(st.get("name")) + tail)
    if bit:
        lines.append("属性：" + "、".join(bit))
    eff = a.get("effect")
    if isinstance(eff, dict):
        desc = _clean(eff.get("description") or "")
        for i, v in enumerate(eff.get("values") or []):
            vals = (v or {}).get("values") or []
            if vals:
                desc = desc.replace("{" + str(i) + "}", "/".join(str(x) for x in vals))
        if eff.get("name") or desc:
            lines.append("弧盘效果「%s」：%s" % (_flat(eff.get("name") or ""), _flat(desc)))
    lines.append("来源：Everness Database " + _EVERNESS_URL + f"/zh-Hant/arcs/{a.get('id', '')}")
    return lines


def _everness_item_lines(i: dict):
    name = _flat(i.get("name") or i.get("id"))
    lines = [f"【异环 · 道具 · {name}】"]
    tags = _join_names(i.get("tags") or [])
    if tags:
        lines.append("标签：" + tags)
    if i.get("quality"):
        lines.append("品质：" + _flat(i.get("quality")))
    if i.get("desc"):
        lines.append("描述：" + _flat(i.get("desc")))
    if i.get("context") and _flat(i.get("context")) != _flat(i.get("desc")):
        lines.append("说明：" + _flat(i.get("context")))
    lines.append("来源：Everness Database " + _EVERNESS_URL + f"/zh-Hant/items/{i.get('id', '')}")
    return lines


def _everness_achievement_lines(a: dict, cat: dict):
    name = _flat(a.get("name") or "?")
    lines = [f"【异环 · 成就 · {name}】"]
    if cat and cat.get("name"):
        lines.append("类别：" + _flat(cat.get("name")))
    if a.get("desc"):
        lines.append("条件：" + _flat(a.get("desc")))
    lines.append("来源：Everness Database " + _EVERNESS_URL + "/zh-Hant/achievements")
    return lines


def _everness_index(rows):
    out = []
    for c in rows:
        if isinstance(c, dict) and c.get("id") is not None:
            out.append((str(c.get("id")), _flat(c.get("name") or c.get("id"))))
    return out


def _everness_lines(c: dict):
    name = _flat(c.get("name") or c.get("id"))
    lines = [f"【异环 · {name}】"]
    desc = _flat(c.get("description") or "")
    if desc:
        lines.append("简介：" + desc)
    el = _join_names(c.get("element") or [])
    if el:
        lines.append("属性：" + el)
    rarity = c.get("rarity")
    if rarity not in (None, ""):
        lines.append("稀有度：" + str(rarity))
    tags = c.get("tags") or {}
    ct = _join_names((tags.get("char_tags") if isinstance(tags, dict) else []) or [])
    if ct:
        lines.append("定位：" + ct)
    at = tags.get("arcs_tags") if isinstance(tags, dict) else None
    if isinstance(at, dict) and at.get("name"):
        lines.append("弧盤類型：" + _flat(at.get("name")))
    prof = c.get("profile") or {}
    if isinstance(prof, dict):
        if prof.get("title"):
            lines.append("稱號：" + _flat(prof.get("title")))
        if prof.get("birthday"):
            lines.append("生日：" + _flat(prof.get("birthday")))
        if prof.get("homePlace"):
            lines.append("所屬：" + _flat(prof.get("homePlace")))
        if prof.get("abilityName"):
            lines.append("異能：" + _flat(prof.get("abilityName")))
        if prof.get("description"):
            lines.append("檔案：" + _flat(prof.get("description")))
        if prof.get("introduction"):
            lines.append("介紹：" + _flat(prof.get("introduction")))
        if prof.get("voiceChinese"):
            lines.append("中文CV：" + _flat(prof.get("voiceChinese")))
    for part in c.get("profile_detail") or []:
        if isinstance(part, dict) and _clean(part.get("desc")):
            lines.append(f"檔案·{_flat(part.get('name') or '')}：" + _flat(part.get("desc")))
    for section_key, label in (
        ("melee", "普通攻擊"), ("skill", "技能"), ("ultraskill", "終結技"),
        ("qte", "QTE"), ("passive", "被動"), ("beginning", "初始"), ("peculiarity", "特異"),
    ):
        for sk in c.get(section_key) or []:
            if not isinstance(sk, dict):
                continue
            typ = _flat(sk.get("type_name") or label)
            nm = _flat(sk.get("name") or "")
            body = _clean(sk.get("desc") or "")
            if not body:
                body = _clean(sk.get("desc_short") or "")
            if not body:
                continue
            line = f"{typ}「{nm}」：" + _flat(body)
            extra = sk.get("additional_desc") or []
            ex = _join_names(extra) if isinstance(extra, list) else ""
            if ex:
                line += "（" + ex + "）"
            lines.append(line)
    stats = c.get("stats") or []
    if stats:
        names = "、".join(_flat(s.get("name")) for s in stats if isinstance(s, dict) and s.get("name"))
        if names:
            lines.append("面板屬性：" + names)
    lines.append("来源：Everness Database " + _EVERNESS_URL + f"/zh-Hant/espers/{c.get('id', '')}")
    lines.append("（完整數值與語音以原站為準）")
    return lines


def _everness_list_kind(kind: str, data, limit: int):
    label = _EVERNESS_KIND_LABELS.get(kind, kind)
    if kind == "events":
        return _everness_event_overview(data, limit)
    rows = _everness_kind_rows(kind, data)
    head = f"【异环 · {label}列表】共 {len(rows)} 项"
    if kind == "items":
        names = "、".join(name for _, name in rows[:120])
        body = names + ("\n…（尚有很多，請直接輸入道具名查單項）" if len(rows) > 120 else "")
    else:
        body = "、".join(name for _, name in rows)
    tail = f"\n提示：用{label}名再查詳情；也可加類別前綴，如「{label} 名字」。"
    return _finish([head, body, tail], "", limit)


def _everness_find_achievement(data, aid):
    for cat in data or []:
        if not isinstance(cat, dict):
            continue
        for a in cat.get("achievements") or []:
            if isinstance(a, dict) and str(a.get("id") or a.get("name") or "") == str(aid):
                return a, cat
    return None, None


async def _everness_render(kind: str, data, row, query: str, mk: str, focus: str, limit: int):
    if kind == "espers":
        c = next((x for x in data if str(x.get("id")) == row[0]), None)
        lines = _everness_lines(c) if c else None
    elif kind == "arcs":
        a = next((x for x in data if str(x.get("id")) == row[0]), None)
        lines = _everness_arc_lines(a) if a else None
    elif kind == "items":
        it = next((x for x in data if str(x.get("id")) == row[0]), None)
        lines = _everness_item_lines(it) if it else None
    elif kind == "events":
        e = next((x for x in data if str(x.get("id")) == row[0]), None)
        lines = _everness_event_lines(e) if e else None
    elif kind == "achievements":
        a, cat = _everness_find_achievement(data, row[0])
        lines = _everness_achievement_lines(a, cat) if a else None
    else:
        lines = None
    if not lines:
        raise _pl().LookupFailure("Everness Database 找不到該資料")
    note = _match_note(row[1], query, mk)
    if note:
        lines.insert(1, note)
    return _finish(lines, focus, limit)


async def _everness_global_search(query: str):
    """在所有已收錄分類搜一個名稱；回 (kind, row, mk)。"""
    datasets = await asyncio.gather(
        *[_everness_raw(k) for k in _EVERNESS_KINDS], return_exceptions=True
    )
    qfold = _fold(query)
    candidates = []
    for idx, (kind, data) in enumerate(zip(_EVERNESS_KINDS, datasets)):
        if isinstance(data, Exception):
            continue
        rows = _everness_kind_rows(kind, data)
        row, mk = _pick_candidate(rows, query)
        if not row:
            continue
        sc = _pl()._text_score(qfold, _fold(row[1]))
        if mk in ("exact", "id"):
            sc = 100.0
        elif mk == "sub":
            sc = max(sc, 94.0)
        candidates.append((sc, idx, kind, data, row, mk))
    if not candidates:
        raise _pl().LookupFailure(
            "Everness Database 找不到「%s」。可用類別前綴：角色／弧盤／道具／活動／成就，例如「異環 活動 王牌一代目」。" % query
        )
    candidates.sort(key=lambda x: (-x[0], x[1]))
    _, _, kind, data, row, mk = candidates[0]
    return kind, data, row, mk


async def lookup_everness(query: str, focus: str = "", limit: int = 6000) -> str:
    plugin = _pl()
    q = str(query or "").strip()
    if not q:
        raise plugin.LookupFailure("請輸入要查的詞條名（例：早霧、勿忘傘、活動）。")
    hint, rest, label = _split_category_hint(q, _EVERNESS_HINTS)
    if hint:
        data = await _everness_raw(hint)
        if not rest:
            return _everness_list_kind(hint, data, limit)
        rows = _everness_kind_rows(hint, data)
        row, mk = _pick_candidate(rows, rest)
        if not row:
            raise plugin.LookupFailure(
                "Everness Database 的%s找不到「%s」。相近：%s" % (_EVERNESS_KIND_LABELS.get(hint, hint), rest, _suggest(rows, rest))
            )
        return await _everness_render(hint, data, row, rest, mk, focus, limit)
    kind, data, row, mk = await _everness_global_search(q)
    return await _everness_render(kind, data, row, q, mk, focus, limit)


def _everness_url(url: str):
    p = urlparse(url)
    seg = [unquote(s) for s in p.path.split("/") if s]
    locales = {"en", "zh-Hans", "zh-Hant", "ja", "ko", "de", "fr", "es", "ru"}
    if seg and seg[0] in locales:
        seg = seg[1:]
    if seg and seg[0] in _EVERNESS_KINDS:
        cat = seg[0]
        if len(seg) >= 2 and cat in ("espers", "arcs", "items"):
            return (cat, seg[1])
        return (cat + "-list", None)
    if not seg:
        return ("espers-list", None)
    return ("unknown", None)


async def everness_url_lookup(url: str, focus: str = "", limit: int = 6000) -> str:
    plugin = _pl()
    kind, cid = _everness_url(url)
    if kind in ("espers", "arcs", "items"):
        data = await _everness_raw(kind)
        rows = _everness_kind_rows(kind, data)
        row = next((r for r in rows if r[0] == str(cid)), None)
        if not row:
            raise plugin.LookupFailure(f"Everness Database 找不到 {kind} id：{cid}")
        return await _everness_render(kind, data, row, row[1], "exact", focus, limit)
    if kind.endswith("-list"):
        base = kind[:-5]
        if base == "espers":
            data = await _everness_list()
            idx = _everness_kind_rows("espers", data)
            text = "Everness Database · 角色列表（%d）\n" % len(idx) + "、".join(name for _, name in idx)
            text += "\n提示：貼 /espers/<id> 角色頁或直接用上方查詢（遊戲選「異環」）。"
            return _finish(text.splitlines(), focus, limit)
        return _everness_list_kind(base, await _everness_raw(base), limit)
    raise plugin.LookupFailure(
        "已偵測到 everness.info（異環資料庫），但目前支援 角色（espers）／弧盤（arcs）／"
        "道具（items）／活動（events）／成就（achievements）頁。"
        "例：https://everness.info/zh-Hant/espers/1003 或 https://everness.info/zh-Hant/items/HunterLvExp"
    )


# ───────────────────────────── sp.everness.info ─────────────────────────────

async def _sp_index():
    cached = _cache_get("sp:index")
    if cached:
        return cached
    payload = {"query": _SP_LIST_QUERY, "variables": {"locale": "zhtw"}}
    raw = await _post_json(_SP_GQL, payload)
    if raw.get("errors"):
        raise RuntimeError("SP GraphQL：" + str(raw.get("errors"))[:200])
    chars = ((raw.get("data") or {}).get("characters")) or []
    rows = []
    for c in chars:
        if isinstance(c, dict):
            nm = _flat(c.get("name") or "")
            nm = re.sub(r"<[^>]+>", "", nm).strip() or str(c.get("id"))
            rows.append((str(c.get("id")), nm))
    if not rows:
        raise RuntimeError("SP Everness Database 角色列表是空的")
    return _cache_set("sp:index", rows)


async def _sp_character(cid: str):
    key = "sp:char:" + str(cid)
    cached = _cache_get(key)
    if cached:
        return cached
    payload = {"query": _SP_CHARACTER_QUERY, "variables": {"id": str(cid), "locale": "zhtw"}}
    raw = await _post_json(_SP_GQL, payload)
    if raw.get("errors"):
        raise RuntimeError("SP GraphQL：" + str(raw.get("errors"))[:200])
    c = (raw.get("data") or {}).get("character")
    if not c:
        return None
    return _cache_set(key, c)


_SP_MOTIVE_DETAIL_QUERY = (
    "query($id:ID!,$locale:String!){motive(id:$id,locale:$locale){"
    "id name desc rarityLabel identityName identityDesc effect{name desc} stats{name values bShowPercent}"
    "}}"
)
_SP_EQUIPMENT_DETAIL_QUERY = (
    "query($id:ID!,$locale:String!,$rarity:Int){equipment(id:$id,locale:$locale,rarity:$rarity){"
    "id name rarityLabel slotName equipType desc backgroundDesc suit{name desc} "
    "affix{name desc attributeType attributeValue} mainStats{name values bShowPercent}"
    "}}"
)
_SP_ITEM_DETAIL_QUERY = (
    "query($id:ID!,$locale:String!){item(id:$id,locale:$locale){"
    "id name rarityLabel typeName desc backgroundDesc"
    "}}"
)
_SP_ACH_QUERY = (
    "query($locale:String!){achievementCategories(locale:$locale){id name groups{name desc "
    "achievements{name desc}}}}"
)
_SP_TUTORIAL_QUERY = (
    "query($locale:String!){tutorialGroups(locale:$locale){id typeName categories{id title content}}}"
)
_SP_KIND_LABELS = {
    "characters": "角色", "motives": "動機", "equipments": "裝備",
    "items": "道具", "achievements": "成就", "tutorials": "教學",
}
_SP_HINTS = {
    "角色": "characters", "人物": "characters", "characters": "characters",
    "动机": "motives", "動機": "motives", "motives": "motives", "motive": "motives", "武器": "motives",
    "装备": "equipments", "裝備": "equipments", "equipments": "equipments", "equipment": "equipments",
    "道具": "items", "物品": "items", "items": "items",
    "成就": "achievements", "achievement": "achievements", "achievements": "achievements",
    "教程": "tutorials", "教学": "tutorials", "教學": "tutorials", "tutorial": "tutorials", "tutorials": "tutorials",
}


async def _sp_gql(query: str, variables: dict):
    raw = await _post_json(_SP_GQL, {"query": query, "variables": variables})
    if raw.get("errors"):
        raise RuntimeError("SP GraphQL：" + str(raw.get("errors"))[:300])
    return raw.get("data") or {}


async def _sp_motives_index():
    cached = _cache_get("sp:motives_index")
    if cached:
        return cached
    data = await _sp_gql("query($locale:String!){motives(locale:$locale,limit:1000){id name}}", {"locale": "zhtw"})
    rows = []
    for m in data.get("motives") or []:
        if isinstance(m, dict) and m.get("id") is not None:
            rows.append((str(m.get("id")), _flat(m.get("name") or m.get("id"))))
    if not rows:
        raise RuntimeError("SP 動機列表是空的")
    return _cache_set("sp:motives_index", rows)


async def _sp_equipments_index():
    cached = _cache_get("sp:equipments_index")
    if cached:
        return cached
    data = await _sp_gql(
        "query($locale:String!){equipments(locale:$locale,limit:1000){id originalId name rarity rarityLabel slotName equipType}}",
        {"locale": "zhtw"},
    )
    best = {}
    for e in data.get("equipments") or []:
        if not isinstance(e, dict):
            continue
        oid = str(e.get("originalId") or e.get("id") or "")
        if not oid:
            continue
        old = best.get(oid)
        try:
            rr = int(e.get("rarity") or 0)
        except Exception:
            rr = 0
        try:
            oldr = int((old or {}).get("rarity") or 0)
        except Exception:
            oldr = 0
        if old is None or rr > oldr:
            best[oid] = e
    if not best:
        raise RuntimeError("SP 裝備列表是空的")
    rows = [(oid, _flat(e.get("name") or oid)) for oid, e in best.items()]
    _cache_set("sp:equipment_meta", best)
    return _cache_set("sp:equipments_index", rows)


async def _sp_items_index():
    cached = _cache_get("sp:items_index")
    if cached:
        return cached
    data = await _sp_gql(
        "query($locale:String!){items(locale:$locale,limit:5000){id name rarityLabel typeName}}",
        {"locale": "zhtw"},
    )
    rows = []
    for it in data.get("items") or []:
        if isinstance(it, dict) and it.get("id") is not None:
            rows.append((str(it.get("id")), _flat(it.get("name") or it.get("id"))))
    if not rows:
        raise RuntimeError("SP 道具列表是空的")
    return _cache_set("sp:items_index", rows)


async def _sp_ach_index():
    cached = _cache_get("sp:ach_index")
    if cached:
        return cached
    data = await _sp_gql(_SP_ACH_QUERY, {"locale": "zhtw"})
    rows = []
    amap = {}
    for ci, cat in enumerate(data.get("achievementCategories") or []):
        if not isinstance(cat, dict):
            continue
        for gi, group in enumerate(cat.get("groups") or []):
            if not isinstance(group, dict):
                continue
            for ai, a in enumerate(group.get("achievements") or []):
                if not isinstance(a, dict):
                    continue
                key = f"{ci}:{gi}:{ai}"
                rows.append((key, _flat(a.get("name") or key)))
                amap[key] = (a, cat, group)
    if not rows:
        raise RuntimeError("SP 成就列表是空的")
    _cache_set("sp:ach_map", amap)
    return _cache_set("sp:ach_index", rows)


async def _sp_tutorials_index():
    cached = _cache_get("sp:tutorials_index")
    if cached:
        return cached
    data = await _sp_gql(_SP_TUTORIAL_QUERY, {"locale": "zhtw"})
    rows = []
    tmap = {}
    for gi, group in enumerate(data.get("tutorialGroups") or []):
        if not isinstance(group, dict):
            continue
        for ci, c in enumerate(group.get("categories") or []):
            if not isinstance(c, dict):
                continue
            key = f"{gi}:{ci}"
            rows.append((key, _flat(c.get("content") or c.get("title") or key)))
            tmap[key] = (c, group)
    if not rows:
        raise RuntimeError("SP 教學列表是空的")
    _cache_set("sp:tut_map", tmap)
    return _cache_set("sp:tutorials_index", rows)


async def _sp_motive_detail(cid: str):
    key = "sp:motive:" + str(cid)
    cached = _cache_get(key)
    if cached:
        return cached
    data = await _sp_gql(_SP_MOTIVE_DETAIL_QUERY, {"id": str(cid), "locale": "zhtw"})
    m = data.get("motive")
    if not m:
        return None
    return _cache_set(key, m)


async def _sp_equipment_detail(cid: str):
    key = "sp:equipment:" + str(cid)
    cached = _cache_get(key)
    if cached:
        return cached
    await _sp_equipments_index()
    meta = (_cache_get("sp:equipment_meta") or {}).get(str(cid)) or {}
    rarity = meta.get("rarity")
    data = await _sp_gql(_SP_EQUIPMENT_DETAIL_QUERY, {"id": str(cid), "locale": "zhtw", "rarity": rarity})
    e = data.get("equipment")
    if not e:
        return None
    return _cache_set(key, e)


async def _sp_item_detail(cid: str):
    key = "sp:item:" + str(cid)
    cached = _cache_get(key)
    if cached:
        return cached
    data = await _sp_gql(_SP_ITEM_DETAIL_QUERY, {"id": str(cid), "locale": "zhtw"})
    it = data.get("item")
    if not it:
        return None
    return _cache_set(key, it)


def _sp_stat_text(stats):
    parts = []
    for s in stats or []:
        if not isinstance(s, dict):
            continue
        vals = s.get("values") or []
        val = ""
        if isinstance(vals, list) and vals and isinstance(vals[-1], (int, float)):
            val = f" {vals[-1]}" + ("%" if s.get("bShowPercent") else "")
        if s.get("name"):
            parts.append(_flat(s.get("name")) + val)
    return "、".join(parts)


def _sp_motive_lines(m: dict):
    name = _flat(m.get("name") or m.get("id"))
    lines = [f"【Silver Palace · 動機 · {name}】"]
    bits = []
    if m.get("rarityLabel"):
        bits.append("稀有度：" + _flat(m.get("rarityLabel")))
    if m.get("identityName"):
        bits.append("身份：" + _flat(m.get("identityName")))
    if bits:
        lines.append("｜".join(bits))
    if m.get("desc"):
        lines.append("描述：" + _flat(m.get("desc")))
    eff = m.get("effect")
    if isinstance(eff, dict) and (eff.get("name") or eff.get("desc")):
        lines.append("效果「%s」：%s" % (_flat(eff.get("name") or ""), _flat(eff.get("desc") or "")))
    st = _sp_stat_text(m.get("stats") or [])
    if st:
        lines.append("面板（滿級）：" + st)
    lines.append("来源：SP Everness Database https://sp.everness.info/zhtw/motive/" + str(m.get("id", "")))
    return lines


def _sp_equipment_lines(e: dict):
    name = _flat(e.get("name") or e.get("id"))
    lines = [f"【Silver Palace · 裝備 · {name}】"]
    bits = []
    if e.get("rarityLabel"):
        bits.append("稀有度：" + _flat(e.get("rarityLabel")))
    if e.get("slotName"):
        bits.append("部位：" + _flat(e.get("slotName")))
    if e.get("equipType"):
        bits.append("類型：" + _flat(e.get("equipType")))
    if bits:
        lines.append("｜".join(bits))
    if e.get("desc"):
        lines.append("描述：" + _flat(e.get("desc")))
    if e.get("backgroundDesc") and _flat(e.get("backgroundDesc")) != _flat(e.get("desc")):
        lines.append("背景：" + _flat(e.get("backgroundDesc")))
    suit = e.get("suit")
    if isinstance(suit, dict) and suit.get("name"):
        lines.append("套裝「%s」：%s" % (_flat(suit.get("name")), _flat(suit.get("desc") or "")))
    aff = e.get("affix")
    if isinstance(aff, list):
        for a in aff:
            if isinstance(a, dict) and a.get("name"):
                lines.append("詞條「%s」：%s" % (_flat(a.get("name")), _flat(a.get("desc") or "")))
    elif isinstance(aff, dict) and aff.get("name"):
        lines.append("詞條「%s」：%s" % (_flat(aff.get("name")), _flat(aff.get("desc") or "")))
    st = _sp_stat_text(e.get("mainStats") or [])
    if st:
        lines.append("主屬性（滿級）：" + st)
    lines.append("来源：SP Everness Database https://sp.everness.info/zhtw/equipment")
    return lines


def _sp_item_lines(it: dict):
    name = _flat(it.get("name") or it.get("id"))
    lines = [f"【Silver Palace · 道具 · {name}】"]
    bits = []
    if it.get("rarityLabel"):
        bits.append("稀有度：" + _flat(it.get("rarityLabel")))
    if it.get("typeName"):
        bits.append("類型：" + _flat(it.get("typeName")))
    if bits:
        lines.append("｜".join(bits))
    if it.get("desc"):
        lines.append("描述：" + _flat(it.get("desc")))
    if it.get("backgroundDesc"):
        lines.append("背景：" + _flat(it.get("backgroundDesc")))
    lines.append("来源：SP Everness Database https://sp.everness.info/zhtw/items")
    return lines


def _sp_achievement_lines(a: dict, cat: dict, group: dict):
    name = _flat(a.get("name") or "?")
    lines = [f"【Silver Palace · 成就 · {name}】"]
    meta = []
    if cat.get("name"):
        meta.append("分類：" + _flat(cat.get("name")))
    if group.get("name"):
        meta.append("系列：" + _flat(group.get("name")))
    if meta:
        lines.append("｜".join(meta))
    if a.get("desc"):
        lines.append("達成條件：" + _flat(a.get("desc")))
    lines.append("来源：SP Everness Database https://sp.everness.info/zhtw/achievements")
    return lines


def _sp_tutorial_lines(c: dict, group: dict):
    title = _flat(c.get("title") or "?")
    lines = [f"【Silver Palace · 教學 · {title}】"]
    if group.get("typeName"):
        lines.append("分類：" + _flat(group.get("typeName")))
    if c.get("content"):
        lines.append("內容：" + _flat(c.get("content")))
    lines.append("来源：SP Everness Database https://sp.everness.info/zhtw/tutorials")
    return lines


def _sp_overview_text(kind: str, rows, limit: int):
    label = _SP_KIND_LABELS.get(kind, kind)
    lines = [f"【Silver Palace · {label}列表】共 {len(rows)} 项"]
    if len(rows) > 100:
        lines.append("、".join(name for _, name in rows[:100]) + "\n…（還有很多，請輸入名稱查單項）")
    else:
        lines.append("、".join(name for _, name in rows))
    lines.append(f"提示：可用「{label} 名稱」查詳情。")
    return _finish(lines, "", limit)


async def _sp_rows_for_kind(kind: str):
    if kind == "characters":
        return await _sp_index()
    if kind == "motives":
        return await _sp_motives_index()
    if kind == "equipments":
        return await _sp_equipments_index()
    if kind == "items":
        return await _sp_items_index()
    if kind == "achievements":
        return await _sp_ach_index()
    if kind == "tutorials":
        return await _sp_tutorials_index()
    raise KeyError(kind)


async def _sp_render(kind: str, rid: str, query: str, mk: str, focus: str, limit: int):
    if kind == "characters":
        c = await _sp_character(rid)
        lines = _sp_lines(c) if c else None
    elif kind == "motives":
        c = await _sp_motive_detail(rid)
        lines = _sp_motive_lines(c) if c else None
    elif kind == "equipments":
        c = await _sp_equipment_detail(rid)
        lines = _sp_equipment_lines(c) if c else None
    elif kind == "items":
        c = await _sp_item_detail(rid)
        lines = _sp_item_lines(c) if c else None
    elif kind == "achievements":
        a = (_cache_get("sp:ach_map") or {}).get(rid)
        lines = _sp_achievement_lines(*a) if a else None
    elif kind == "tutorials":
        t = (_cache_get("sp:tut_map") or {}).get(rid)
        lines = _sp_tutorial_lines(*t) if t else None
    else:
        lines = None
    if not lines:
        raise _pl().LookupFailure("Silver Palace 資料庫找不到該資料")
    if mk:
        name = lines[0].split("·")[-1].strip("】 ").strip()
        note = _match_note(name, query, mk)
        if note:
            lines.insert(1, note)
    return _finish(lines, focus, limit)


async def _sp_global_search(q: str):
    kinds = ["characters", "motives", "equipments", "items", "achievements", "tutorials"]
    results = await asyncio.gather(*[_sp_rows_for_kind(k) for k in kinds], return_exceptions=True)
    qf = _fold(q)
    cands = []
    for idx, (kind, rows) in enumerate(zip(kinds, results)):
        if isinstance(rows, Exception):
            continue
        row, mk = _pick_candidate(rows, q)
        if not row:
            continue
        sc = _pl()._text_score(qf, _fold(row[1]))
        if mk in ("exact", "id"):
            sc = 100.0
        elif mk == "sub":
            sc = max(sc, 94.0)
        cands.append((sc, idx, kind, row, mk))
    if not cands:
        raise _pl().LookupFailure(
            "Silver Palace 資料庫找不到「%s」。可用類別：角色／動機（武器）／裝備／道具／成就／教學。" % q
        )
    cands.sort(key=lambda x: (-x[0], x[1]))
    _, _, kind, row, mk = cands[0]
    return kind, row, mk


def _sp_lines(c: dict):
    name = _flat(c.get("name") or c.get("id"))
    lines = [f"【Silver Palace · {name}】"]
    meta = []
    if c.get("rarityLabel"):
        meta.append("稀有度：" + _flat(c.get("rarityLabel")))
    if c.get("elementName"):
        meta.append("屬性：" + _flat(c.get("elementName")))
    if c.get("tagName"):
        meta.append("定位：" + _flat(c.get("tagName")))
    if c.get("identityName"):
        meta.append("身份：" + _flat(c.get("identityName")))
    if c.get("birthday"):
        meta.append("生日：" + _flat(c.get("birthday")))
    if meta:
        lines.append("｜".join(meta))
    for key, label in (("elementDesc", "屬性說明"), ("tagDesc", "定位說明")):
        if c.get(key):
            lines.append(label + "：" + _flat(c.get(key)))
    stats = c.get("stats") or []
    if stats:
        parts = []
        for s in stats:
            if not isinstance(s, dict):
                continue
            vals = s.get("values") or []
            val = ""
            if isinstance(vals, list) and vals and isinstance(vals[-1], (int, float)):
                val = f" {vals[-1]}" + ("%" if s.get("bShowPercent") else "")
            parts.append(_flat(s.get("name") or "") + val)
        if parts:
            lines.append("面板（滿級）：「" + "、".join(parts) + "」")
    for ab in c.get("abilities") or []:
        if not isinstance(ab, dict):
            continue
        typ = _flat(ab.get("typeName") or "")
        nm = _flat(ab.get("name") or "")
        intro = _clean(ab.get("intro") or ab.get("briefIntro") or "")
        if intro:
            lines.append(f"{typ}「{nm}」：" + _flat(intro))
    bio = c.get("bio") or {}
    if isinstance(bio, dict):
        for key, label in (("description", "介紹"), ("likes", "喜歡"), ("dislikes", "討厭"), ("skills", "特長")):
            if bio.get(key):
                lines.append(label + "：" + _flat(bio.get(key)))
        imp = bio.get("impressions")
        if isinstance(imp, list) and imp:
            lines.append("印象：" + "／".join(_flat(x) for x in imp if _flat(x)))
        for it in bio.get("intel") or []:
            if isinstance(it, dict) and it.get("content"):
                lines.append(f"情報·{_flat(it.get('title') or '')}：" + _flat(it.get("content")))
    lines.append("来源：SP Everness Database https://sp.everness.info/zhtw/characters/" + str(c.get("id", "")))
    lines.append("（完整數值與語音以原站為準）")
    return lines


async def lookup_sp(query: str, focus: str = "", limit: int = 6000) -> str:
    plugin = _pl()
    q = str(query or "").strip()
    if not q:
        raise plugin.LookupFailure("請輸入要查的詞條名，或輸入「角色」「動機」「裝備」「道具」「成就」「教學」等類別。")
    qs = plugin.to_simp(q).strip()
    if qs.lower() in ("活动", "活動", "events", "event") or qs.startswith("活动 "):
        raise plugin.LookupFailure(
            "Silver Palace 網站目前沒有活動頁（所以冇活動資料可加）；已收錄：角色／動機（武器）／裝備／道具／成就／教學。"
        )
    hint, rest, label = _split_category_hint(qs, _SP_HINTS)
    if hint:
        rows = await _sp_rows_for_kind(hint)
        if not rest:
            return _sp_overview_text(hint, rows, limit)
        row, mk = _pick_candidate(rows, rest)
        if not row:
            raise plugin.LookupFailure(
                "Silver Palace 的%s找不到「%s」。相近：%s" % (_SP_KIND_LABELS.get(hint, hint), rest, _suggest(rows, rest))
            )
        return await _sp_render(hint, row[0], rest, mk, focus, limit)
    # 先試角色（最常用），唔中再搜全部其他分類
    crow, cmk = _pick_candidate(await _sp_index(), qs)
    if crow and cmk in ("exact", "id", "sub"):
        return await _sp_render("characters", crow[0], qs, cmk, focus, limit)
    try:
        kind, row, mk = await _sp_global_search(qs)
        return await _sp_render(kind, row[0], qs, mk, focus, limit)
    except plugin.LookupFailure:
        raise plugin.LookupFailure(
            "Silver Palace 資料庫找不到「%s」。可用類別：角色／動機（武器）／裝備／道具／成就／教學。" % q
        )


def _sp_url(url: str):
    p = urlparse(url)
    seg = [unquote(s) for s in p.path.split("/") if s]
    if seg and seg[0] not in ("characters", "motive", "equipment", "items", "achievements", "tutorials"):
        seg = seg[1:]  # locale (zhtw/en/zh/...)
    if not seg:
        return ("characters-list", None)
    head = seg[0]
    if head == "characters":
        if len(seg) >= 2 and seg[1]:
            return ("characters", seg[1])
        return ("characters-list", None)
    if head == "motive":
        return ("motives", seg[1]) if len(seg) >= 2 and seg[1] else ("motives-list", None)
    if head == "equipment":
        return ("equipments", seg[1]) if len(seg) >= 2 and seg[1] else ("equipments-list", None)
    if head == "items":
        return ("items", seg[1]) if len(seg) >= 2 and seg[1] else ("items-list", None)
    if head == "achievements":
        return ("achievements-list", None)
    if head == "tutorials":
        return ("tutorials-list", None)
    return ("unknown", None)


async def sp_url_lookup(url: str, focus: str = "", limit: int = 6000) -> str:
    plugin = _pl()
    kind, cid = _sp_url(url)
    if kind == "characters":
        return await _sp_render("characters", cid, "", "exact", focus, limit)
    if kind == "equipments":
        # URL 可能用 71201011_5 或 71201011；索引用 originalId。
        await _sp_equipments_index()
        meta = _cache_get("sp:equipment_meta") or {}
        if str(cid) not in meta and str(cid).split("_")[0] in meta:
            cid = str(cid).split("_")[0]
        return await _sp_render("equipments", str(cid), "", "exact", focus, limit)
    if kind in ("motives", "items"):
        return await _sp_render(kind, cid, "", "exact", focus, limit)
    if kind.endswith("-list"):
        base = kind[:-5]
        rows = await _sp_rows_for_kind(base)
        return _sp_overview_text(base, rows, limit)
    raise plugin.LookupFailure(
        "已偵測到 sp.everness.info（Silver Palace 資料庫），支援 角色／動機／裝備／道具／成就／教學 頁。"
        "例：https://sp.everness.info/zhtw/characters/1001 或 https://sp.everness.info/zhtw/motive/12051001"
    )


# ───────────────────────────── ww.nanoka.cc（鳴潮） ─────────────────────────────
# Nanoka 的鳴潮資料庫是 SvelteKit 前端；實際資料在 static.nanoka.cc/ww/<版本>/。
# 主清單在 character/weapon/echo/monster/sonata.json，zh 詳情在 zh/ 下。

def _ww_text(value) -> str:
    s = str(value or "")
    s = s.replace("{SPACE}", " ").replace("<unbreak>", "").replace("</unbreak>", "")
    s = re.sub(r"<te\s+href=[^>]*>(.*?)</te>", r"\1", s, flags=re.I | re.S)
    s = re.sub(r"<[^>]+>", "", s)
    s = _html.unescape(s)
    return s.strip()


def _ww_desc(value, params=None) -> str:
    s = _ww_text(value)
    vals = []
    if isinstance(params, list):
        if params and isinstance(params[0], list):
            vals = params[0]
        else:
            vals = params
    for i, val in enumerate(vals):
        if isinstance(val, (dict, list)):
            val = ""
        s = s.replace("{%d}" % i, _ww_text(val))
    return re.sub(r"\s+", " ", s).strip()


def _ww_name(entry) -> str:
    if not isinstance(entry, dict):
        return ""
    for key in ("zh", "name", "en"):
        val = entry.get(key)
        if isinstance(val, dict):
            val = val.get("zh") or val.get("en") or ""
        if val:
            return _ww_text(val)
    return ""


def _ww_num(value, digits: int = 0) -> str:
    try:
        n = float(value)
    except Exception:
        return "-"
    if digits <= 0:
        return f"{round(n):,}"
    return f"{n:,.{digits}f}"


def _ww_level_entries(stats):
    if not isinstance(stats, dict):
        return []
    direct = []
    for key, val in stats.items():
        if str(key).isdigit() and isinstance(val, dict) and any(x in val for x in ("life", "atk", "def")):
            direct.append((int(key), val))
    if direct:
        return direct
    out = []
    for group in stats.values():
        if not isinstance(group, dict):
            continue
        for level, val in group.items():
            if str(level).isdigit() and val is not None:
                out.append((int(level), val))
    return out


def _ww_max_stats(stats):
    entries = _ww_level_entries(stats)
    if not entries:
        return 0, None
    return max(entries, key=lambda pair: pair[0])


def _ww_stat_text(stat) -> str:
    if not isinstance(stat, dict):
        return ""
    name = _ww_text(stat.get("name"))
    try:
        n = float(stat.get("value"))
    except Exception:
        return name
    if stat.get("is_percent"):
        val = f"{n / 100:.2f}%"
    elif stat.get("is_ratio"):
        val = f"{n * 100:.1f}%"
    else:
        val = f"{round(n):,}"
    return f"{name} {val}".strip()


async def _ww_version() -> str:
    manifest = _cache_get("ww:manifest")
    if manifest is None:
        manifest = await _fetch_json(_WW_MANIFEST_URL, timeout=20)
        if not isinstance(manifest, dict):
            raise _pl().LookupFailure("Nanoka 清单读取失败。")
        _cache_set("ww:manifest", manifest, 900)
    ww = manifest.get("ww") if isinstance(manifest, dict) else None
    if not isinstance(ww, dict):
        raise _pl().LookupFailure("Nanoka 清单中找不到鳴潮数据。")
    ver = str(ww.get("latest") or ww.get("live") or "").strip()
    if not ver:
        raise _pl().LookupFailure("Nanoka 清单中找不到鳴潮版本号。")
    return ver


async def _ww_json(rel: str, timeout: float = 45.0):
    version = await _ww_version()
    rel = str(rel or "").lstrip("/")
    key = f"ww:{version}:{rel}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    data = await _fetch_json(f"{_WW_STATIC}/ww/{version}/{rel}", timeout=timeout)
    return _cache_set(key, data, 1800)


async def _ww_rows(kind: str):
    rows = []
    if kind == "character":
        data = await _ww_json("character.json")
        entries = data.items() if isinstance(data, dict) else []
    elif kind == "weapon":
        data = await _ww_json("weapon.json")
        entries = data.items() if isinstance(data, dict) else []
    elif kind == "echo":
        data = await _ww_json("echo.json")
        entries = data.items() if isinstance(data, dict) else []
    elif kind == "monster":
        data = await _ww_json("monster.json")
        entries = data.items() if isinstance(data, dict) else []
    elif kind == "sonata":
        data = await _ww_json("sonata.json")
        entries = data.items() if isinstance(data, dict) else []
    elif kind == "item":
        data = await _ww_json("zh/item.json")
        entries = data.items() if isinstance(data, dict) else []
    elif kind == "achievement":
        data = await _ww_json("zh/achievement/achievement.json")
        entries = (data.get("achievement") or {}).items() if isinstance(data, dict) else []
    else:
        raise _pl().LookupFailure("不支援的鳴潮資料類別：" + str(kind))
    for ident, entry in entries:
        if not isinstance(entry, dict):
            continue
        name = _ww_name(entry)
        if name:
            rows.append((str(ident), name, entry))
    return rows


async def _ww_item_name_map():
    cached = _cache_get("ww:item:names")
    if cached is not None:
        return cached
    data = await _ww_json("zh/item.json")
    out = {}
    if isinstance(data, dict):
        for key, entry in data.items():
            name = _ww_name(entry)
            if name:
                out[str(key)] = name
    return _cache_set("ww:item:names", out, 1800)


async def _ww_weapon_name_map():
    cached = _cache_get("ww:weapon:names")
    if cached is not None:
        return cached
    data = await _ww_json("weapon.json")
    out = {}
    if isinstance(data, dict):
        for key, entry in data.items():
            name = _ww_name(entry)
            if name:
                out[str(key)] = name
    return _cache_set("ww:weapon:names", out, 1800)


def _ww_materials_text(entries, names) -> str:
    parts = []
    if isinstance(entries, list):
        for item in entries:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or "")
            value = item.get("value")
            name = names.get(key) or ("贝币" if key == "2" else key)
            if name:
                parts.append(f"{name}×{value}")
    return "、".join(parts)


def _ww_set_desc(value, params=None) -> str:
    if isinstance(value, dict) and isinstance(value.get("zh"), dict):
        value = value.get("zh")
    if isinstance(value, dict):
        return _ww_desc(value.get("desc") or value.get("description"), value.get("param") if params is None else params)
    return _ww_desc(value, params)


async def _ww_overview(focus: str, limit: int) -> str:
    version = await _ww_version()
    kinds = [("character", "角色"), ("weapon", "武器"), ("echo", "声骸"), ("monster", "怪物"),
             ("sonata", "合鸣套装"), ("item", "道具"), ("achievement", "成就")]
    results = await asyncio.gather(*[_ww_rows(k) for k, _ in kinds], return_exceptions=True)
    counts = []
    for (kind, label), result in zip(kinds, results):
        if isinstance(result, list):
            counts.append(f"{label} {len(result)} 个")
    lines = [
        f"Nanoka 鳴潮資料庫（ww.nanoka.cc）· 版本 {version}",
        f"來源：{_WW_SITE}/",
        "收錄：" + "、".join(counts),
        "查詢方法：hoyo_database(game=\"鸣潮\", query=\"散华\")；可加類別前綴：角色／武器／声骸／怪物／道具／合鸣／成就。",
        "支援網址：https://ww.nanoka.cc/character/1102、/weapon/...、/echo/...、/monster/...、/item/...、/achievement。",
        "重點欄位：角色技能、共鸣链、推荐配装、突破材料；武器屬性與效果；声骸技能與合鸣套裝效果；怪物、道具、成就查詢。",
    ]
    return _finish(lines, focus, limit)


async def _ww_category_overview(kind: str, focus: str, limit: int) -> str:
    rows = await _ww_rows(kind)
    label = _WW_CATEGORY_LABELS.get(kind, kind)
    route = {"sonata": "echo"}.get(kind, kind)
    lines = [
        f"Nanoka 鳴潮資料庫 · {label}（共 {len(rows)} 个）",
        f"來源：{_WW_SITE}/{route}",
    ]
    for ident, name, _ in rows[:180]:
        lines.append(f"{name}（{ident}）")
    return _finish(lines, focus, limit)


async def _ww_render_character(ident: str, entry: dict, data: dict, focus: str, limit: int, note: str = "") -> str:
    name = _ww_name(data) or _ww_name(entry)
    nickname = _ww_text(data.get("nick_name") or entry.get("nickname") or "")
    head = f"Nanoka 鳴潮資料庫 · 角色 · {name}"
    if nickname:
        head += f"（{nickname}）"
    head += note
    lines = [head, f"來源：{_WW_SITE}/character/{ident}"]
    rarity = data.get("rarity", entry.get("rank"))
    element = data.get("element", entry.get("element"))
    weapon = data.get("weapon", entry.get("weapon"))
    element_name = _WW_ELEMENTS.get(int(element), str(element)) if element is not None else "-"
    weapon_name = _WW_WEAPON_TYPES.get(int(weapon), str(weapon)) if weapon is not None else "-"
    lines.append(f"稀有度：{rarity}星 ｜ 属性：{element_name} ｜ 武器类型：{weapon_name}")
    tags = []
    for tag in (data.get("tag") or {}).values():
        if isinstance(tag, dict) and tag.get("name"):
            tags.append(_ww_text(tag.get("name")))
    if tags:
        lines.append("定位标签：" + "、".join(tags))
    info = data.get("chara_info") or {}
    if isinstance(info, dict):
        bits = []
        for label, key in (("生日", "birth"), ("性别", "sex"), ("出身", "country"), ("所属", "influence")):
            val = _ww_text(info.get(key))
            if val:
                bits.append(f"{label} {val}")
        if bits:
            lines.append("档案：" + " ｜ ".join(bits))
    desc = _ww_desc(data.get("desc") or entry.get("desc"))
    if desc:
        lines.append("简介：" + desc)
    level, stats = _ww_max_stats(data.get("stats"))
    if isinstance(stats, dict):
        lines.append(
            f"满级基础属性（Lv.{level}）：生命 {_ww_num(stats.get('life'))} ｜ 攻击 {_ww_num(stats.get('atk'))} ｜ 防御 {_ww_num(stats.get('def'))}"
        )
    rec = data.get("recommend") or {}
    if isinstance(rec, dict):
        rec_bits = []
        weapon_ids = rec.get("weapon") or []
        if isinstance(weapon_ids, list) and weapon_ids:
            try:
                weapon_names = await _ww_weapon_name_map()
            except Exception:
                weapon_names = {}
            rec_bits.append("推荐武器：" + "、".join(weapon_names.get(str(x), str(x)) for x in weapon_ids))
        if rec.get("property"):
            rec_bits.append("推荐属性：" + _ww_text(rec.get("property")))
        if isinstance(rec.get("param"), list) and rec.get("param"):
            rec_bits.append("推荐参数：" + "、".join(_ww_text(x) for x in rec.get("param") if not isinstance(x, (dict, list))))
        if rec_bits:
            lines.append("推荐配装：" + "；".join(rec_bits))
    skills = []
    for node in (data.get("skill_trees") or {}).values():
        if not isinstance(node, dict) or node.get("node_type") not in (2, 3):
            continue
        skill = node.get("skill") or {}
        if not isinstance(skill, dict):
            continue
        sname = _ww_text(skill.get("name"))
        sdesc = _ww_desc(skill.get("desc") or skill.get("simple_desc"), skill.get("param"))
        stype = _ww_text(skill.get("type")) or ("战斗技能" if int(node.get("node_type") or 0) == 2 else "固有技能")
        if sname or sdesc:
            skills.append((int(node.get("coordinate") or 0), int(node.get("node_type") or 0), stype, sname, sdesc))
    for _, _node_type, stype, sname, sdesc in sorted(skills):
        lines.append(f"{stype}：{sname} — {sdesc}" if sdesc else f"{stype}：{sname}")
    forte = data.get("forte") or {}
    if isinstance(forte, dict):
        for item in forte.get("desc_list") or []:
            text = _ww_desc(item)
            if text:
                lines.append("共鸣回路：" + text)
        for item in (forte.get("skill_input_list") or {}).values():
            if isinstance(item, dict) and item.get("desc"):
                lines.append("共鸣回路操作：" + _ww_desc(item.get("desc"), item.get("param")))
    chains = data.get("chains") or {}
    if isinstance(chains, dict):
        for key in sorted(chains, key=lambda x: (not str(x).isdigit(), int(x) if str(x).isdigit() else str(x))):
            chain = chains.get(key)
            if not isinstance(chain, dict):
                continue
            cname = _ww_text(chain.get("name"))
            cdesc = _ww_desc(chain.get("desc"), chain.get("param"))
            lines.append(f"共鸣链 {key}：{cname} — {cdesc}" if cdesc else f"共鸣链 {key}：{cname}")
    ascensions = data.get("ascensions") or {}
    if isinstance(ascensions, dict) and ascensions:
        try:
            item_names = await _ww_item_name_map()
        except Exception:
            item_names = {}
        for key in sorted(ascensions, key=lambda x: (not str(x).isdigit(), int(x) if str(x).isdigit() else str(x))):
            materials = _ww_materials_text(ascensions.get(key), item_names)
            if materials:
                lines.append(f"突破材料（阶段 {key}）：{materials}")
    story_focus = any(word in str(focus or "") for word in ("故事", "背景", "剧情", "档案", "设定", "故事"))
    if story_focus:
        for idx, story in enumerate(data.get("stories") or [], 1):
            if isinstance(story, dict):
                lines.append(f"角色故事 {idx} {_ww_text(story.get('title'))}：{_ww_desc(story.get('content'))}")
    return _finish(lines, focus, limit)


async def _ww_render_weapon(ident: str, entry: dict, data: dict, focus: str, limit: int, note: str = "") -> str:
    name = _ww_name(data) or _ww_name(entry)
    lines = [f"Nanoka 鳴潮資料庫 · 武器 · {name}{note}", f"來源：{_WW_SITE}/weapon/{ident}"]
    rarity = data.get("rarity", entry.get("rank"))
    wtype = data.get("type", entry.get("type"))
    lines.append(f"稀有度：{rarity}星 ｜ 武器类型：{_WW_WEAPON_TYPES.get(int(wtype), str(wtype)) if wtype is not None else '-'}")
    desc = _ww_desc(data.get("desc") or entry.get("desc"))
    if desc:
        lines.append("描述：" + desc)
    level, stats = _ww_max_stats(data.get("stats"))
    if isinstance(stats, list):
        text = " ｜ ".join(x for x in (_ww_stat_text(s) for s in stats) if x)
        if text:
            lines.append(f"满级属性（Lv.{level}）：{text}")
    effect = _ww_desc(data.get("effect"), data.get("param"))
    if effect:
        ename = _ww_text(data.get("effect_name"))
        lines.append(("武器效果" + (f"「{ename}」" if ename else "") + "（精炼1）：" + effect))
    ascensions = data.get("ascensions") or {}
    if isinstance(ascensions, dict) and ascensions:
        try:
            item_names = await _ww_item_name_map()
        except Exception:
            item_names = {}
        for key in sorted(ascensions, key=lambda x: (not str(x).isdigit(), int(x) if str(x).isdigit() else str(x))):
            materials = _ww_materials_text(ascensions.get(key), item_names)
            if materials:
                lines.append(f"突破材料（阶段 {key}）：{materials}")
    return _finish(lines, focus, limit)


async def _ww_render_echo(ident: str, entry: dict, data: dict, focus: str, limit: int, note: str = "") -> str:
    name = _ww_name(data) or _ww_name(entry)
    lines = [f"Nanoka 鳴潮資料庫 · 声骸 · {name}{note}", f"來源：{_WW_SITE}/echo/{ident}"]
    bits = []
    if data.get("type"):
        bits.append("类型：" + _ww_text(data.get("type")))
    if data.get("intensity") is not None:
        iv = data.get("intensity")
        bits.append("强度：" + (_WW_INTENSITY.get(int(iv), str(iv)) if str(iv).isdigit() else _ww_text(iv)))
    if data.get("code"):
        bits.append("编号：" + _ww_text(data.get("code")))
    if data.get("place"):
        bits.append("地区：" + _ww_text(data.get("place")))
    if bits:
        lines.append(" ｜ ".join(bits))
    rarity = data.get("rarity") or entry.get("rank")
    if isinstance(rarity, list) and rarity:
        lines.append("声骸星级：" + "、".join(str(x) for x in rarity) + "星")
    skill = data.get("skill") or {}
    if isinstance(skill, dict):
        sdesc = _ww_desc(skill.get("desc") or skill.get("simple_desc"), skill.get("param"))
        if sdesc:
            lines.append("声骸技能：" + sdesc)
    for gid, group in (data.get("group") or {}).items():
        if not isinstance(group, dict):
            continue
        gname = _ww_name(group) or str(gid)
        lines.append("合鸣套装：" + gname)
        for piece, value in (group.get("set") or {}).items():
            if isinstance(value, dict):
                text = _ww_set_desc(value)
                if text:
                    lines.append(f"  {piece}件套：{text}")
    monster_info = data.get("monster_info")
    if monster_info:
        lines.append(f"对应怪物：{_WW_SITE}/monster/{monster_info}")
    return _finish(lines, focus, limit)


async def _ww_render_monster(ident: str, entry: dict, data: dict, focus: str, limit: int, note: str = "") -> str:
    name = _ww_name(data) or _ww_name(entry)
    lines = [f"Nanoka 鳴潮資料庫 · 怪物 · {name}{note}", f"來源：{_WW_SITE}/monster/{ident}"]
    element = data.get("element", entry.get("element"))
    rarity = data.get("rarity", entry.get("rank"))
    lines.append(f"稀有度：{rarity} ｜ 属性：{_WW_ELEMENTS.get(int(element), str(element)) if element is not None else '-'}")
    desc = _ww_desc(data.get("desc") or data.get("desc_open"))
    if desc:
        lines.append("描述：" + desc)
    open_desc = _ww_desc(data.get("desc_open"))
    if open_desc and open_desc != desc:
        lines.append("生态/补充：" + open_desc)
    level, stats = _ww_max_stats(data.get("stats"))
    if isinstance(stats, dict):
        lines.append(
            f"满级基础属性（Lv.{level}）：生命 {_ww_num(stats.get('life'))} ｜ 攻击 {_ww_num(stats.get('atk'))} ｜ 防御 {_ww_num(stats.get('def'))}"
        )
    if data.get("echo"):
        lines.append(f"对应声骸：{_WW_SITE}/echo/{data.get('echo')}")
    return _finish(lines, focus, limit)


async def _ww_render_sonata(ident: str, entry: dict, data: dict, focus: str, limit: int, note: str = "") -> str:
    name = _ww_name(entry)
    lines = [f"Nanoka 鳴潮資料庫 · 合鸣套装 · {name}{note}", f"来源：{_WW_SITE}/echo"]
    lines.append(f"套装 ID：{ident}")
    sets = entry.get("set") or {}
    for piece, value in sets.items():
        if isinstance(value, dict):
            text = _ww_set_desc(value)
            if text:
                lines.append(f"{piece}件套：" + text)
    return _finish(lines, focus, limit)


async def _ww_render_item(ident: str, entry: dict, data: dict, focus: str, limit: int, note: str = "") -> str:
    name = _ww_name(data) or _ww_name(entry)
    lines = [f"Nanoka 鳴潮資料庫 · 道具 · {name}{note}", f"來源：{_WW_SITE}/item/{ident}"]
    rarity = data.get("rarity", entry.get("rank"))
    tags = data.get("tag") or entry.get("tag") or []
    lines.append(f"稀有度：{rarity} ｜ 标签：" + "、".join(_ww_text(x) for x in tags if x) if tags else f"稀有度：{rarity}")
    desc = _ww_desc(data.get("desc"))
    if desc:
        lines.append("描述：" + desc)
    bg = _ww_desc(data.get("bg"))
    if bg:
        lines.append("背景：" + bg)
    sources = data.get("source") or []
    if sources:
        lines.append("获取来源：" + "、".join(_ww_text(x) for x in sources if x))
    return _finish(lines, focus, limit)


async def _ww_render_achievement(ident: str, entry: dict, data: dict, focus: str, limit: int, note: str = "") -> str:
    name = _ww_name(entry) or _ww_text(entry.get("name"))
    lines = [f"Nanoka 鳴潮資料庫 · 成就 · {name}{note}", f"来源：{_WW_SITE}/achievement"]
    cat_name = ""
    group_name = ""
    for cat in (data.get("category") or {}).values():
        if not isinstance(cat, dict):
            continue
        for gid, group in (cat.get("group") or {}).items():
            if str(gid) == str(entry.get("group")):
                cat_name = _ww_text(cat.get("name"))
                group_name = _ww_text(group.get("name")) if isinstance(group, dict) else ""
                break
        if group_name:
            break
    if cat_name or group_name:
        lines.append("分类：" + " ｜ ".join(x for x in (cat_name, group_name) if x))
    desc = _ww_desc(entry.get("desc"))
    if desc:
        lines.append("内容：" + desc)
    return _finish(lines, focus, limit)


async def _ww_render(kind: str, row, mk: str, query: str, focus: str, limit: int) -> str:
    ident, name, entry = row
    note = _match_note(name, query, mk)
    if kind == "character":
        data = await _ww_json(f"zh/character/{ident}.json")
        return await _ww_render_character(ident, entry, data if isinstance(data, dict) else {}, focus, limit, note)
    if kind == "weapon":
        data = await _ww_json(f"zh/weapon/{ident}.json")
        return await _ww_render_weapon(ident, entry, data if isinstance(data, dict) else {}, focus, limit, note)
    if kind == "echo":
        data = await _ww_json(f"zh/echo/{ident}.json")
        return await _ww_render_echo(ident, entry, data if isinstance(data, dict) else {}, focus, limit, note)
    if kind == "monster":
        data = await _ww_json(f"zh/monster/{ident}.json")
        return await _ww_render_monster(ident, entry, data if isinstance(data, dict) else {}, focus, limit, note)
    if kind == "sonata":
        return await _ww_render_sonata(ident, entry, entry, focus, limit, note)
    if kind == "item":
        data = entry
        try:
            item_all = await _ww_json("zh/item_all.json", timeout=60)
            if isinstance(item_all, dict) and isinstance(item_all.get(str(ident)), dict):
                data = item_all[str(ident)]
        except Exception:
            data = entry
        return await _ww_render_item(ident, entry, data, focus, limit, note)
    if kind == "achievement":
        try:
            data = await _ww_json("zh/achievement/achievement.json")
        except Exception:
            data = {}
        return await _ww_render_achievement(ident, entry, data if isinstance(data, dict) else {}, focus, limit, note)
    raise _pl().LookupFailure("不支援的鳴潮資料類別：" + str(kind))


async def _ww_lookup_kind(kind: str, query: str, focus: str, limit: int) -> str:
    rows = await _ww_rows(kind)
    row, mk = _pick_candidate(rows, query)
    if not row:
        raise _pl().LookupFailure(
            f"Nanoka 鳴潮資料庫找不到「{query}」。相近：" + _suggest(rows, query)
        )
    return await _ww_render(kind, row, mk, query, focus, limit)


async def lookup_ww(query: str, focus: str = "", limit: int = 6000) -> str:
    q = str(query or "").strip()
    if not q:
        return await _ww_overview(focus, limit)
    kind_hint, rest, _label = _split_category_hint(q, _WW_CATEGORY_HINTS)
    if kind_hint == "overview":
        return await _ww_overview(focus, limit)
    if kind_hint:
        if not rest:
            return await _ww_category_overview(kind_hint, focus, limit)
        return await _ww_lookup_kind(kind_hint, rest, focus, limit)
    kinds = ["character", "weapon", "echo", "monster", "sonata", "item", "achievement"]
    fuzzy = None
    for kind in kinds:
        try:
            rows = await _ww_rows(kind)
        except Exception:
            continue
        row, mk = _pick_candidate(rows, q)
        if row and mk in ("exact", "id", "sub"):
            return await _ww_render(kind, row, mk, q, focus, limit)
        if row and fuzzy is None:
            fuzzy = (kind, row, mk)
    if fuzzy:
        kind, row, mk = fuzzy
        return await _ww_render(kind, row, mk, q, focus, limit)
    raise _pl().LookupFailure(
        "Nanoka 鳴潮資料庫找不到「%s」。可加類別前綴：角色／武器／声骸／怪物／道具／合鸣／成就。" % q
    )


async def ww_url_lookup(url: str, focus: str = "", limit: int = 6000) -> str:
    host_key, _parsed = _key_from_url(url)
    if host_key != "ww":
        raise _pl().LookupFailure("不是 ww.nanoka.cc 的網址：" + str(url))
    p = urlparse(url.strip())
    path_parts = [unquote(x) for x in p.path.split("/") if x]
    if not path_parts:
        return await _ww_overview(focus, limit)
    head = path_parts[0].lower()
    if head in ("character", "weapon", "echo", "monster", "item"):
        if len(path_parts) < 2:
            return await _ww_category_overview(head, focus, limit)
        ident = path_parts[1]
        rows = await _ww_rows(head)
        row = next((r for r in rows if str(r[0]) == str(ident)), None)
        if not row:
            raise _pl().LookupFailure(
                f"Nanoka 鳴潮資料庫找不到 {head} id：{ident}。相近：" + _suggest(rows, ident)
            )
        return await _ww_render(head, row, "id", ident, focus, limit)
    if head == "achievement":
        return await _ww_category_overview("achievement", focus, limit)
    if head in ("sonata", "echo-set"):
        return await _ww_category_overview("sonata", focus, limit)
    raise _pl().LookupFailure(
        "Nanoka 鳴潮資料庫只支援 /character、/weapon、/echo、/monster、/item、/achievement 網址。"
    )


# ───────────────────────────── dispatch ─────────────────────────────

async def lookup_game(game: str, query: str, focus: str = "", limit: int = 6000) -> str:
    key, canonical = _other_game_key(game)
    focus = _focus_for_site(key, focus)
    if key == "promilia":
        return await lookup_promilia(query, focus, limit)
    if key == "everness":
        return await lookup_everness(query, focus, limit)
    if key == "sp":
        return await lookup_sp(query, focus, limit)
    if key == "ww":
        return await lookup_ww(query, focus, limit)
    raise _pl().LookupFailure("不支援的資料庫遊戲：" + str(game))


async def lookup_database_url(url: str, focus: str = "", limit: int = 6000) -> str:
    key, p = _key_from_url(url)
    focus = _focus_for_site(key, focus)
    if key == "promilia":
        return await promilia_url_lookup(url, focus, limit)
    if key == "everness":
        return await everness_url_lookup(url, focus, limit)
    if key == "sp":
        return await sp_url_lookup(url, focus, limit)
    if key == "ww":
        return await ww_url_lookup(url, focus, limit)
    raise _pl().LookupFailure("不是已支援的資料庫網址：" + str(url))
