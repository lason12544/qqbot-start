#!/usr/bin/env python
"""Voice finder: search HuggingFace for character voice datasets and build a GPT-SoVITS reference voice.

Flow (all local, nothing is uploaded):
  search(query)        -> candidate datasets (id, downloads, license, gated)
  inspect(dataset)     -> config/split + whether rows carry a transcript and playable audio
  clips(dataset, ...)  -> up to N short clips (3–10 s) with transcript, preview URL
  build(dataset, idx)  -> download one clip, convert to 32 kHz mono wav via ffmpeg, save under voice-refs/

Downloaded audio is game material: voice-refs/ is git-ignored and never leaves the machine.
The HuggingFace datasets-server (no login, no key) is used for rows; datasets that do not expose
a transcript or audio through it are reported as unusable instead of guessing.
"""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

import requests

import common
import voice_client

HF = "https://huggingface.co"
DS = "https://datasets-server.huggingface.co"
UA = {"User-Agent": "qqbotstart-voice-hunt/1.0"}
MIN_SEC, MAX_SEC = 3.2, 9.6  # GPT-SoVITS wants 3–10 s; keep a margin
TEXT_KEYS = ("voice_text", "text", "transcription", "transcript", "sentence", "script", "normalized_text", "source_script_text", "caption")


def _get(url, **kw):
    kw.setdefault("timeout", 30)
    kw.setdefault("headers", UA)
    return requests.get(url, **kw)


def _license(card: dict) -> str:
    lic = (card or {}).get("license")
    if isinstance(lic, list):
        lic = ", ".join(str(x) for x in lic)
    return str(lic or "未標示")


# 角色名 → (英文名, 遊戲關鍵字)。資料集通常用遊戲名（starrail-voice），很少用角色名，所以要兩邊都搜。
ALIASES = {}


def _add(game, pairs):
    for zh, en in pairs.items():
        for z in zh.split("/"):
            ALIASES[z] = (en, [game])


_add("genshin", {"芙寧娜/芙宁娜": "Furina", "雷電將軍/雷电将军/雷神": "Raiden Shogun", "胡桃": "Hu Tao", "甘雨": "Ganyu", "鍾離/钟离": "Zhongli",
                 "那維萊特/那维莱特": "Neuvillette", "納西妲/纳西妲": "Nahida", "神里綾華/神里绫华": "Kamisato Ayaka", "神里綾人/神里绫人": "Kamisato Ayato",
                 "溫迪/温迪": "Venti", "刻晴": "Keqing", "八重神子": "Yae Miko", "夜蘭/夜兰": "Yelan", "珊瑚宮心海/珊瑚宫心海": "Sangonomiya Kokomi",
                 "可莉": "Klee", "菲謝爾/菲谢尔": "Fischl", "艾梅莉埃": "Emilie", "瑪維卡/玛薇卡": "Mavuika", "希諾寧/希诺宁": "Chiori", "琳妮特": "Lynette",
                 "林尼": "Lyney", "夏洛蒂": "Charlotte", "娜維婭/娜维娅": "Navia", "千織/千织": "Chiori", "克洛琳德": "Clorinde", "阿蕾奇諾/阿蕾奇诺": "Arlecchino",
                 "散兵/流浪者": "Wanderer", "艾爾海森/艾尔海森": "Alhaitham", "赛诺/賽諾": "Cyno", "提納里/提纳里": "Tighnari", "迪希雅": "Dehya",
                 "派蒙": "Paimon", "空": "Aether", "熒/荧": "Lumine"})
_add("starrail", {"流螢/流萤": "Firefly", "黃泉/黄泉": "Acheron", "花火": "Sparkle", "卡芙卡": "Kafka", "銀狼/银狼": "Silver Wolf", "三月七": "March 7th",
                  "符玄": "Fu Xuan", "砂金": "Aventurine", "昔漣/昔涟": "Cyrene", "海瑟音": "Hysilens", "緋染/绯染": "Hysilens", "遐蝶": "Castorice",
                  "長夜月/长夜月": "Evernight", "大黑塔": "The Herta", "黑塔": "Herta", "阮梅": "Ruan Mei", "羅剎/罗刹": "Luocha", "藿藿": "Huohuo",
                  "知更鳥/知更鸟": "Robin", "星期日": "Sunday", "飛霄/飞霄": "Feixiao", "雲璃/云璃": "Yunli", "刃": "Blade", "丹恆/丹恒": "Dan Heng",
                  "瓦爾特/瓦尔特": "Welt", "姬子": "Himeko", "布洛妮婭/布洛妮娅": "Bronya", "希兒/希儿": "Seele", "托帕": "Topaz", "貊澤/貊泽": "Moze",
                  "波提歐/波提欧": "Boothill", "翡翠": "Jade", "風堇/风堇": "Hyacine", "白厄": "Phainon", "縹祈/缥祈": "Tribbie", "阿格萊雅/阿格莱雅": "Aglaea"})
_add("zenless", {"艾蓮/艾莲": "Ellen", "雅": "Miyabi", "朱鳶/朱鸢": "Zhu Yuan", "簡/简": "Jane", "妮可": "Nicole", "安比": "Anby", "比利": "Billy", "可琳": "Corin",
                 "11號/11号": "Soldier 11", "星見雅/星见雅": "Miyabi", "柳": "Yanagi", "憲兵/宿": "Harumasa", "扳機/扳机": "Trigger", "耀嘉音": "Yixuan",
                 "伊芙琳": "Evelyn", "麗娜/丽娜": "Lighter", "莱卡恩": "Lycaon", "猫又": "Nekomata", "珂蕾妲": "Koleda", "嘉音": "Hugo"})
_add("wuthering", {"愛彌斯/爱弥斯": "Aemeath", "散華/散华": "Sanhua", "今汐": "Jinhsi", "椿": "Camellya", "長離/长离": "Changli", "相里要": "Xiangli Yao",
                   "守岸人": "The Shorekeeper", "卡提希婭/卡提希娅": "Cartethyia", "菲比": "Phoebe", "洛可可": "Roccia", "布蘭特/布兰特": "Brant",
                   "坎特蕾拉": "Cantarella", "贊妮/赞妮": "Zani", "夏空": "Ciaccona", "露帕": "Lupa", "弗洛洛": "Phrolova", "千咲": "Chisa", "絲柯克": "Luuk Herssen"})
_add("arknights", {"阿米婭/阿米娅": "Amiya", "陳/陈": "Ch'en", "銀灰/银灰": "SilverAsh", "艾雅法拉": "Eyjafjalla", "能天使": "Exusiai", "德克薩斯/德克萨斯": "Texas",
                   "W": "W", "塔露拉": "Talulah", "凱爾希/凯尔希": "Kal'tsit", "博士": "Doctor", "斯卡蒂": "Skadi", "拉普蘭德/拉普兰德": "Lappland"})
ALIASES.update({"初音未來": ("Hatsune Miku", []), "初音未来": ("Hatsune Miku", [])})
_EN = {}
for _zh, (_en, _g) in list(ALIASES.items()):
    _EN.setdefault(_en.lower(), (_en, _g))


def resolve_name(query: str):
    """中文或英文名 → (英文名, 遊戲列表)；不認識的名字原樣當英文名、不限遊戲。"""
    q = str(query or '').strip()
    if q in ALIASES:
        return ALIASES[q]
    hit = _EN.get(q.lower())
    return hit if hit else (q, [])

# 角色 → 遊戲（HF 資料集 speaker 欄位用英文名；沒列到的角色，使用者直接打英文名也能搜）
GAME_WORDS = {"genshin": ["genshin"], "starrail": ["starrail", "star-rail", "hsr", "honkai-star", "honkai_star"], "wuthering": ["wuthering", "wuwa"],
              "zenless": ["zenless", "zzz"], "arknights": ["arknights"]}
VOICE_WORDS = ("voice", "audio", "speech", "tts", "vo", "dialog", "line")


# 已確認可用（有文字稿＋可取得音檔＋speaker 欄）的大型多角色語音集；搜尋時若角色屬於該遊戲就直接列出。
KNOWN_GAME_SETS = {
    "genshin": ["simon3000/genshin-voice"],
    "starrail": ["simon3000/starrail-voice"],
    "zenless": ["simon3000/zenless-voice"],
    "arknights": ["deepghs/arknights_voices_zh", "deepghs/arknights_voices_jp", "deepghs/arknights_voices_en"],
    "wuthering": ["Juicesyo/WutheringWaves-Encore-voice-zh", "Juicesyo/WutheringWaves-Encore-voice-en"],
}


def _hf_list(q: str):
    r = _get(HF + "/api/datasets", params={"search": q, "limit": 30, "full": "true"})
    r.raise_for_status()
    return r.json()


def search(query: str, limit: int = 14):
    """Candidate datasets for a character. Expands CJK names and also searches by game name."""
    query = str(query or "").strip()
    if len(query) < 2:
        raise RuntimeError("請輸入角色名（至少 2 個字）")
    eng, games = resolve_name(query)
    terms = [query] if eng == query else [eng, query]
    for g in games:
        terms += [g + " voice", g + "-voice", g]
    if not games:
        terms += [eng + " voice", eng + " audio"]
    seen, out = set(), []
    for q in dict.fromkeys(terms):
        try:
            items = _hf_list(q)
        except Exception as exc:
            if not out:
                raise RuntimeError("HuggingFace 搜尋失敗：" + str(exc)[:120])
            continue
        for d in items:
            ds = d.get("id")
            if not ds or ds in seen:
                continue
            tags = [str(t) for t in (d.get("tags") or [])]
            card = d.get("cardData") or {}
            cats = card.get("task_categories") or []
            low = ds.lower()
            is_audio = any(t in ("modality:audio", "task_categories:text-to-speech", "task_categories:automatic-speech-recognition",
                                 "task_categories:audio-classification") for t in tags) or any("speech" in str(c) or "audio" in str(c) for c in cats) \
                or any(w in low for w in VOICE_WORDS)
            if not is_audio:
                continue
            # 角色專屬資料集，或遊戲語音資料集（可按角色欄位篩選）才算相關
            named = eng.lower().replace(" ", "") in low.replace("-", "").replace("_", "").replace(" ", "")
            game_hit = any(w in low for g in games for w in GAME_WORDS.get(g, [g]))
            if not (named or game_hit or not games):
                continue
            seen.add(ds)
            out.append({
                "id": ds, "downloads": int(d.get("downloads") or 0), "likes": int(d.get("likes") or 0),
                "license": _license(card), "gated": bool(d.get("gated")), "url": "%s/datasets/%s" % (HF, ds),
                "character": eng, "byCharacter": named,
            })
    # 已知遊戲語音集：即使搜尋沒撈到也補上（角色專屬的排在前面，大型多角色集排在後面但一定有）
    have = {x["id"] for x in out}
    for g in games:
        for ds in KNOWN_GAME_SETS.get(g, []):
            if ds in have:
                continue
            try:
                d = _get(HF + "/api/datasets/" + ds).json()
            except Exception:
                continue
            out.append({"id": ds, "downloads": int(d.get("downloads") or 0), "likes": int(d.get("likes") or 0),
                        "license": _license(d.get("cardData") or {}), "gated": bool(d.get("gated")),
                        "url": "%s/datasets/%s" % (HF, ds), "character": eng, "byCharacter": False, "gameSet": g})
    out.sort(key=lambda x: (x["gated"], not x["byCharacter"], -x["downloads"]))
    return out[:limit]

def _splits(ds: str):
    r = _get(DS + "/splits", params={"dataset": ds})
    if not r.ok:
        raise RuntimeError("這個資料集不能用（HuggingFace 回 %s）" % r.status_code)
    sp = r.json().get("splits") or []
    if not sp:
        raise RuntimeError("資料集沒有可讀取的分割")
    return sp


def _rows(ds: str, config: str, split: str, offset: int = 0, length: int = 100):
    r = _get(DS + "/rows", params={"dataset": ds, "config": config, "split": split, "offset": offset, "length": length}, timeout=60)
    if not r.ok:
        raise RuntimeError("讀取資料列失敗（HTTP %s）" % r.status_code)
    return r.json()


def _audio_src(row: dict):
    # 沒有 audio 欄、只有 file_url 的資料集（例如 deepghs/arknights_voices_*）
    u = row.get("file_url")
    if isinstance(u, str) and u.startswith("http") and not any(isinstance(v, list) and v and isinstance(v[0], dict) and v[0].get("src") for v in row.values()):
        return "file_url", u

    for k, v in row.items():
        if isinstance(v, list) and v and isinstance(v[0], dict) and v[0].get("src"):
            return k, v[0]["src"]
    return "", ""


def _text_of(row: dict) -> str:
    for k in TEXT_KEYS:
        v = row.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


SPEAKER_COLS = ("speaker", "character", "npcName", "char_id", "name", "Speaker")
LANG_COL = "language"
LANG_HINT = {"zh": ("Chinese(PRC)", "Chinese", "zh", "zh-CN", "Mandarin"), "ja": ("Japanese", "ja"), "en": ("English", "en"), "ko": ("Korean", "ko")}


def _filter_rows(ds: str, cfg: str, spl: str, where: str, length: int = 100, budget: float = 70.0):
    """datasets-server 第一次篩選某資料集會先建索引（503，每次可卡約 20 秒）。同一條件重試，總等待有上限。"""
    t0 = time.time()
    last = ""
    while True:
        try:
            r = _get(DS + "/filter", params={"dataset": ds, "config": cfg, "split": spl, "where": where, "length": length}, timeout=35)
        except Exception as exc:
            return [], "連線逾時" if "Timeout" in type(exc).__name__ else str(exc)[:60]
        if r.ok:
            return [x.get("row", {}) | {"_idx": x.get("row_idx")} for x in r.json().get("rows") or []], ""
        last = "HTTP %s" % r.status_code
        if r.status_code != 503 or time.time() - t0 > budget:
            break
        time.sleep(3)
    if last == "HTTP 503":
        last = "HuggingFace 正在為這個資料集建立篩選索引，請 1–2 分鐘後再試一次"
    return [], last

def _rows_any(ds: str, config: str, split: str):
    """first-rows 最穩（固定前 ~100 列）；失敗才試 rows。回傳 (rows, error)。"""
    last = ""
    for ep, params in (("first-rows", {}), ("rows", {"offset": 0, "length": 100})):
        r = _get(DS + "/" + ep, params={"dataset": ds, "config": config, "split": split, **params}, timeout=60)
        if r.ok:
            rows = [x.get("row", {}) | {"_idx": x.get("row_idx")} for x in r.json().get("rows") or []]
            if rows:
                return rows, ""
        else:
            last = "HTTP %s" % r.status_code
            try:
                last += " " + str(r.json().get("error") or "")[:90]
            except Exception:
                pass
    return [], last or "沒有資料列"


def _pick(rows, cfg, spl, want):
    out = []
    for r in rows:
        txt = _text_of(r)
        _, src = _audio_src(r)
        n = len(txt)
        # 3–10 秒大約對應 8–45 個中文字／20–140 個英文字母；先粗篩，下載後再用 ffprobe 精確驗證
        if not txt or not src or n < 8 or n > 140 or re.search(r"[{}<>#\[\]]", txt):  # 遊戲佔位符（{NICKNAME}、{M#him.}）不是實際唸出的字
            continue
        out.append({"idx": r["_idx"], "text": txt, "src": src, "config": cfg, "split": spl, "id": str(r.get("id") or r.get("ingame_filename") or "")})
        if len(out) >= want * 2:
            break
    return out


def clips(ds: str, config: str = "", split: str = "train", want: int = 8, character: str = "", lang: str = ""):
    """Usable clips (transcript + audio url). With `character`, filter by the dataset's speaker column."""
    sps = _splits(ds)
    order = [s for s in sps if not config or s["config"] == config] or sps
    order.sort(key=lambda s: (s["split"] != "train", s["config"] not in ("default", "all")))
    problems = []
    for sp in order[:6]:
        cfg, spl = sp["config"], sp["split"]
        rows, err = _rows_any(ds, cfg, spl)
        if not rows:
            problems.append("%s：%s" % (cfg, err))
            continue
        col, _ = _audio_src(rows[0])
        if not col:
            problems.append("%s：音檔欄位不能經 datasets-server 取得" % cfg)
            continue
        if not any(_text_of(r) for r in rows):
            problems.append("%s：沒有文字稿欄位" % cfg)
            continue
        spk_col = next((c for c in SPEAKER_COLS if c in rows[0]), "")
        used_filter = ""
        if character and spk_col:
            eng_name = resolve_name(character)[0]
            names = [character] + ([eng_name] if eng_name.lower() != character.lower() else []) + [k for k, (e, _g) in ALIASES.items() if e.lower() == eng_name.lower()]
            names = list(dict.fromkeys(names))
            lower = {n.lower() for n in names}
            def _who(r):
                v = str(r.get(spk_col) or "").strip().lower()
                m = re.match(r"^char_\d+_(.+)$", v)  # 明日方舟 char_002_amiya → amiya
                return m.group(1) if m else v
            lowern = {n.lower().replace(" ", "").replace("'","") for n in names}
            local = [r for r in rows if _who(r) in lower or _who(r).replace("_", "") in lowern]
            if lang and LANG_COL in rows[0]:
                hints = {x.lower() for x in LANG_HINT.get(lang, ())}
                by_lang = [r for r in local if str(r.get(LANG_COL) or "").lower() in hints]
                local = by_lang  # 指定語言時不退回其他語言（否則中文請求會拿到英文句）
            if len(local) >= 4:
                rows, used_filter = local, "local"  # 前 100 列已經有這個角色：不必呼叫篩選端點
            else:
                q = lambda s: s.replace("'", "''")
                en_name = resolve_name(character)[0]
                if spk_col == "char_id":  # 明日方舟：char_002_amiya
                    cond = "\"%s\" LIKE '%%%s'" % (spk_col, q(en_name.lower().replace(" ", "").replace("'", "")))
                else:
                    cond = "\"%s\"='%s'" % (spk_col, q(en_name))
                if lang and LANG_COL in rows[0]:
                    lv = next((x for x in LANG_HINT.get(lang, ()) if x[0].isupper()), "")
                    if lv:
                        cond += " AND \"%s\"='%s'" % (LANG_COL, q(lv))
                got, ferr = _filter_rows(ds, cfg, spl, cond)
                if not got and LANG_COL in rows[0] and lang:
                    hint_vals = LANG_HINT.get(lang, ())
                    for lv in hint_vals:
                        got, ferr = _filter_rows(ds, cfg, spl, "\"%s\"='%s' AND \"%s\"='%s'" % (spk_col, q(en_name), LANG_COL, q(lv)), budget=25)
                        if got:
                            break
                if not got and " AND " in cond:  # 該語言沒有就放寬為不限語言
                    got, ferr = _filter_rows(ds, cfg, spl, cond.split(" AND ")[0], budget=25)
                if not got:
                    problems.append("%s：找不到角色「%s」的台詞（%s）" % (cfg, character, ferr or "此資料集沒有這個角色"))
                    continue
                rows, used_filter = got, cond
        if lang and LANG_COL in rows[0]:
            hv = {x.lower() for x in LANG_HINT.get(lang, ())}
            same = [r for r in rows if str(r.get(LANG_COL) or '').lower() in hv]
            if same:
                rows = same
            elif character:
                problems.append('%s：這個角色沒有「%s」語音' % (cfg, lang))
                continue
        out = _pick(rows, cfg, spl, want)
        if out:
            return {"dataset": ds, "config": cfg, "split": spl, "clips": out, "total_scanned": len(rows),
                    "filtered": bool(used_filter), "speakerColumn": spk_col}
        problems.append("%s：沒有長度合適的句子" % cfg)
    raise RuntimeError("這個資料集不能用（" + "；".join(problems[:3]) + "）")

def _ffprobe_seconds(path: Path) -> float:
    ffprobe = Path(r"D:\QQbot\ffmpeg-master-latest-win64-gpl\bin\ffprobe.exe")
    exe = str(ffprobe) if ffprobe.exists() else "ffprobe"
    r = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
                       capture_output=True, text=True, timeout=30)
    return float((r.stdout or "0").strip() or 0)


def _ffmpeg() -> str:
    p = Path(r"D:\QQbot\ffmpeg-master-latest-win64-gpl\bin\ffmpeg.exe")
    return str(p) if p.exists() else "ffmpeg"


def fetch_clip(src: str, dest_wav: Path):
    """Download -> 32 kHz mono wav. Returns duration seconds. Raises when outside 3–10 s."""
    tmp = dest_wav.with_suffix(".src")
    r = _get(src, timeout=60, stream=True)
    if not r.ok:
        raise RuntimeError("下載音檔失敗（HTTP %s）" % r.status_code)
    size = 0
    with open(tmp, "wb") as fh:
        for chunk in r.iter_content(65536):
            size += len(chunk)
            if size > 15 * 1024 * 1024:
                raise RuntimeError("音檔太大")
            fh.write(chunk)
    try:
        sec = _ffprobe_seconds(tmp)
        if not (MIN_SEC <= sec <= MAX_SEC):
            raise RuntimeError("音檔長度 %.1f 秒，不在 3–10 秒範圍" % sec)
        p = subprocess.run([_ffmpeg(), "-y", "-v", "error", "-i", str(tmp), "-ac", "1", "-ar", "32000", str(dest_wav)],
                           capture_output=True, text=True, timeout=60)
        if p.returncode != 0 or not dest_wav.exists():
            raise RuntimeError("轉檔失敗：" + (p.stderr or "")[:120])
        return sec
    finally:
        try:
            tmp.unlink()
        except Exception:
            pass


def preview(src: str) -> tuple[bytes, str]:
    """Bytes of the original clip for in-browser playback."""
    r = _get(src, timeout=60)
    if not r.ok:
        raise RuntimeError("下載音檔失敗（HTTP %s）" % r.status_code)
    if len(r.content) > 8 * 1024 * 1024:
        raise RuntimeError("音檔太大")
    data = r.content
    mime = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
    if not mime.startswith("audio/"):
        # datasets-server 常回 binary/octet-stream：按檔頭判斷，瀏覽器才肯播
        if data[:4] == b"RIFF": mime = "audio/wav"
        elif data[:4] == b"OggS": mime = "audio/ogg"
        elif data[:3] == b"ID3" or data[:2] == b"\xff\xfb": mime = "audio/mpeg"
        elif data[:4] == b"fLaC": mime = "audio/flac"
        else: mime = "audio/wav"
    return data, mime


def build(ds: str, label: str, clip: dict, lang: str = "zh", license_note: str = "") -> dict:
    """Create voice-refs/<id>.wav and add an enabled GPT-SoVITS voice to voice-config.json."""
    voice_client.REF_DIR.mkdir(exist_ok=True)
    # id 只允許英數；中文名稱轉成拼音不可行，就用資料集名稱當前綴，仍可讀（例：Genshin-Furina-Chinese）
    vid = re.sub(r"[^A-Za-z0-9_\-]", "", re.sub(r"\s+", "_", label.strip()))[:24]
    if not vid:
        vid = re.sub(r"[^A-Za-z0-9_\-]", "", ds.split("/")[-1])[:24] or ("hf" + str(int(time.time()) % 100000))
    base = vid
    cfg = voice_client.load_config()
    taken = {v["id"] for v in cfg["voices"]}
    n = 2
    while vid in taken:
        vid = "%s_%d" % (base, n)
        n += 1
    dest = voice_client.REF_DIR / (vid + ".wav")
    sec = fetch_clip(clip["src"], dest)
    text = str(clip["text"]).strip()
    cfg["voices"].append({
        "id": vid, "label": label.strip()[:60] or vid, "engine": "gptsovits",
        "edgeVoice": "zh-HK-HiuGaaiNeural", "rate": 0, "pitch": 0,
        "refAudio": dest.name, "refText": text[:300], "refLang": lang, "textLang": lang,
        "source": {"dataset": ds, "license": license_note[:80], "clipId": str(clip.get("id") or clip.get("idx"))},
    })
    saved = voice_client.save_config(cfg)
    return {"voiceId": vid, "seconds": round(sec, 1), "file": dest.name, "voices": len(saved["voices"])}
