# mai-web-mcp — local_mai-web 的 MCP 移植版

來源：`C:\Users\YOUR_NAME\Downloads\local_mai-web.zip`（原本是 MaiBot `maibot_sdk` 的 Python 插件）。
`original\plugin.py` 是原 zip 的 plugin.py 加上 **2026-12-24 繁中／模糊搜尋** 的修改（原始版備份在
`..\backups\mai-web-plugin.py.*.orig.bak`）；本資料夾另加了一個小 shim 跟 MCP stdio 外殼，讓 DSH 的
`dsh-mcp-client` 可以直接用它的兩個工具。

## 為什麼不是「把 zip 丟進 plugins」

`_manifest.json` 是 MaiBot manifest（`maibot_sdk` 2.x、`@Command` / `@Tool`、`self.ctx.send.text`），
DSH 用的是 Cordis/JS 插件、qq-bridge 沒有 Python 插件載入器。直接放進去只會 `No module named 'maibot_sdk'`。
所以這裡把它**移植成 DSH 可用的 MCP server**，不是把 MaiBot 整包跑起來。

## 做了什麼

```
mai-web-mcp\
  original\plugin.py      原 zip 的 plugin.py + 繁中／模糊搜尋修改（2026-12-24）
  maibot_sdk\             最小 shim：Field / PluginConfigBase / MaiBotPlugin / Tool / Command
                          + types.ToolParameterInfo / ToolParamType
  server.py               FastMCP stdio server；輸入容錯、輸出轉繁體；實際查詢呼叫原 plugin.lookup()
  query.py                控制台「試查米遊圖鑑」用的一次性查詢（印 JSON，UTF-8）
  install.mjs             把 mcp-mai-web 寫進 cordis.patch.yml + qq-tool-restrict.mjs 白名單
  test_mcp_client.py      獨立 smoke test（MCP stdio：list_tools + 呼叫）
  .venv\                  Python 3.13 venv（mcp 1.30.0、aiohttp、beautifulsoup4、yarl、
                          opencc-python-reimplemented、rapidfuzz）
```

### MCP 工具（名字與原 plugin 的 @Tool 相同）

| 工具（DSH 前綴 `mcp__mai-web__`） | 用途 |
|---|---|
| `read_public_webpage(url, focus?)` | 讀公開 http/https 網頁，抓正文摘錄；有 SSRF 防護（擋本機／內網，沿用原 plugin） |
| `hoyo_database(game, query, focus?)` | 原神／崩鐵／絕區零：官方圖鑑、BWIKI、Nanoka 深淵 |

### 繁體中文 + 模糊／別名搜尋（2026-12-24 加）
- 輸入：`server.py` 先把 game/query/focus 用 OpenCC `t2s` 轉簡體再查（資料源都是簡體）；`原神 芙寧娜` 這種
  整串丟在 game、或 `芙寧娜 元素爆發` 整串丟在 query 也容錯自動拆。
- 輸出：`server.py` 用 OpenCC `s2tw` 全部轉繁體（臺灣正體）；BWIKI／米遊社／Nanoka 原文都變繁體。
- 模糊：`original/plugin.py` 加了 `_fold` / `_text_score` / `_fuzzy_matches`（rapidfuzz WRatio + difflib 後備）：
  完全符合分數 100、子字串 ≥94、其餘兩字 query 門檻 58、三字以上 55；命中的話開頭顯示`（已匹配：「芙寧哪」→「芙寧娜」）`。
  角色優先於名片等雜項；Nanoka 索引也用同一套 fuzzy。真找不到時列出相近詞條。
- 別名表 `NICKNAME_ALIASES`：水神→芙寧娜、芙芙→芙寧娜、雷神→雷電將軍、草神→納西妲、岩神→鍾離、
  萬葉→楓原萬葉、水龍王→那維萊特、飲月→丹恒·飲月、艾蓮→艾蓮·喬、雅→星見雅…（更多看 plugin.py）
- `focus` 口語對應：大招／大絕→元素爆發（原神）或終結技（其他）；普攻→普通攻擊；e技能→元素戰技。
- 實測：`原神 芙寧哪 →（已匹配）芙寧娜`、`原神 水神 大招 → 元素爆發 萬衆狂歡`、`崩鐵 黃泉姐 終結技 → 黃泉`、
  `原神 芙寧娜 元素爆發`（完整繁體）都成功。長查詢首次約 2–13 秒（來源站台速度）。

### DSH 設定裡的 env（重要）
`cordis.patch.yml` 的 `mcp-mai-web` 加了 `PYTHONUTF8: '1'`、`PYTHONIOENCODING: 'utf-8'`（`install.mjs` 也會寫）。
不加的話 DSH 的預設 locale 會讓 stdout 用 cp950，邊界中文會變亂碼。

### 控制台上的位置（2026-12-24 新增）
`http://localhost:3199/` 新增「插件 · MCP」卡片：列出四個 MCP（snowluma／snowluma-host／web-search-safe／mai-web），
其中 mai-web 有「MCP 運行中」、兩個工具名、功能 chips、白名單狀態、PID；下面有「試查米遊圖鑑」表單，
直接走 `/api/mai-web/query` → `query.py` 試模糊搜尋。狀態來源：`GET /api/plugins`。

- serverName：`mai-web`，stdio。
- 已改 `C:\Users\YOUR_NAME\.dsh\profiles\desktop\cordis.patch.yml`：在 `# === qq-bridge MCP END ===` 前加了
  `id: mcp-mai-web` 的 `- insert:`（v1 handler）。同時把 `mcp__mai-web__` 前綴加入
  `D:\QQbot\QQbridge\plugins\qq-agent-presets\qq-tool-restrict.mjs` 的 `SAFE_PREFIXES`，
  否則 QQ preset 的執行期白名單會拒絕這些工具。
- 兩個檔案都備份在 `..\backups\`（`cordis.patch.yml.<時間>.maiweb.bak`、`qq-tool-restrict.mjs.<時間>.bak`）。
- `install.mjs` 可重跑（idempotent）；如果之後重跑 `D:\QQbot\QQbridge\scripts\setup-dsh.mjs desktop`，
  它只重寫 `MANAGED_MCP_IDS` 那三條，`mcp-mai-web` 的 insert 會被保留（id 不在 managed 清單）。真不見了再跑 install.mjs。

### 生效狀況（2026-12-24）
- 改完 `cordis.patch.yml` 後，**這台 12-23 版 DSH 直接熱載入**：出現新的 python child
  `...\mai-web-mcp\.venv\Scripts\python.exe ...\server.py`；本 session 也直接呼叫
  `mcp__mai-web__hoyo_database` 成功（回傳原神芙宁娜元素爆發 + BWIKI/Nanoka 資料，約 1977 字）。
- 所以不用重開 DSH 就能用（若你的 DSH 版本不熱載入，完整退出再開即可）。
- 之後問bot「用圖鑑查崩鐵的黃泉終結技」之類，它就能用 `mcp__mai-web__hoyo_database`。
  若它說沒有這個工具：先完全退出 DSH 再開一次（確保白名單 plugin 也重載）。

## 手動測試

```powershell
$py = 'D:\QQbot\QQbotStart\mai-web-mcp\.venv\Scripts\python.exe'
& $py 'D:\QQbot\QQbotStart\mai-web-mcp\test_mcp_client.py' https://example.com
```

（venv 的 Python 3.13；`mcp` pin 在 1.x，因為 2.x 把 FastMCP 改名成 MCPServer。這支 MCP server 只用在 localhost stdio，沒有開 port。）

## 2026-12-24 18:00 — 三個新資料庫 + 貼網址檢測 + 完整模式

- 新增 `mai-web-mcp\more_sites.py`：即時讀三個公開資料庫（不內嵌資料、不做訓練；按照使用者要求查詢）。
  - **promilia.wiki**（藍色星原：旅謠）：`/hero` 列表 → 抓角色卡 → 讀頁面 preload 的 `/assets/json/*.json.gz`（aiohttp 手動 gunzip）。
  - **everness.info**（異環 / NTE）：`https://api.everness.info/data/main/zh-Hant/espers.json`（2.8MB，包含全部 29 名 espers 的 profile、技能等；快取 30 分鐘）。
  - **sp.everness.info**（Silver Palace / SP）：POST `https://sp.everness.info/api/graphql`（locale `zhtw`）；`characters` 列 + `character(id)` 詳情，只取需要欄位（約 3KB response）。
  - 三站都走 `_pick_candidate` 同一個模糊邏輯（exact / id / substring / plugin fuzzy）。
  - `focus` 別名：大招/終結技 → 異環 `終結`（資料是「極軌終結」）、Silver Palace `絕技`、星原 `星決技`。
  - `_fetch_bytes` / `_post_json` 都有一次 retry（之前一次 promilia 冷啟動 30s timeout；retry 後正常，後來 0.6s 成功）。
  - plugin.lookup timeout 由 23 → 70 秒；server.mjs query child timeout 90 秒；MCP client toolCallTimeoutMs 改 151000（改這個值觸發 DSH 熱重載，最後 process 33212）。
- **新遊戲**：`hoyo_database` game 可傳「藍色星原」「異環」「Silver Palace」（也接受 NTE / SP / Azur Promilia / Neverness to Everness 等 alias）。`server.py._GAMES` 增相應字讓整串丟在 game 的容錯 split 生效。
- **貼網址檢測**：`read_public_webpage(url, focus?, limit?)` 的 lookup 現在會偵測新站（`more_sites.is_database_url`），直接結構化輸出；`promilia.wiki/hero/101003`、`everness.info/zh-Hant/espers/1003`、`sp.everness.info/zhtw/characters/1001` 都實測成功。首頁/列表頁 (`/hero`、`.../espers`、`.../characters`) 會回角色清單；其他分類會明確說只支援角色頁。普通網址仍走原本 `read_public_webpage`。
- **控制台**：插件區改名「試查遊戲資料庫」，game select 加新 optgroup（藍色星原：旅謠 / 異環（NTE） / Silver Palace（SP））；新增「完整模式」checkbox（預設 6000 字，勾選 12000）；新增「貼上資料庫網址檢測」input + 按鈕 → `POST /api/mai-web/url`（server → `query.py` url 模式 → app.lookup('', url, ...)）。
  - `server.mjs`：新增 `runMaiWebChild`（共用 exec / JSON parse）、`runMaiWebQuery` 收 limit、`runMaiWebUrl`、`/api/mai-web/url` route；`maiWebLimit` clamp 400–30000；`/api/plugins` features 加新三站與「貼網址檢測」。
  - `query.py`：`limit` 參數（預設 6000）、`url` 參數（若 game 查詢的 query 以 http 開頭也自動當 URL）；stdout UTF-8 已修。
- **「試查不全」**：原因一是 3200 字上限（combined 把 wiki 主體和 Nanoka 各分 1600 字），二是 Nanoka 無 focus 時以前只回 `summary + lines[0]`（只顯示第一招）。
  - 已改 combined：兩邊都用完整 limit 取得，再按實際長度分（Nanoka 通常短，剩的給 wiki），不再死板一半；過長才截，並在尾端加提示「已按本機回應長度上限截斷；可用 focus 縮小範圍，或把 limit 調高／於控制台勾選『完整模式』」。
  - 已改 nanoka 無 focus 時回 `summary + 全部 lines`（按 limit 截）。
  - 實測「崩鐵 流螢」無 focus：3200 字=3022 + 截斷提示；6000 字=5982 + 提示；12000 字=8665 字完整（沒有截斷提示，包含完整星魂+技能+終結技+全部 Nanoka 技能）。所以之前看到不全是舊預設上限／舊 Nanoka 行為，不是抓不到；現在可勾「完整模式」。
- 已實測：MCP `hoyo_database(game=異環, query=早霧, focus=大招, limit=...)` → 「極軌終結」；`hoyo_database(game=崩鐵, query=流螢, limit=12000)` → 8665 字完整；`read_public_webpage(url=sp.everness.info/zhtw/characters/1001, focus=大招)` → 絕技。
- 注意：`everness.info` robots.txt Content-Signal 是 search=yes, ai-train=no, use=reference → 我們只在使用者查詢時即時讀取、不存庫不訓練，符合 reference/搜尋；不要把這三站資料拿去訓練或大量爬。

## 2026-12-24 18:45 — 擴充分類＋活動＋951 群活躍

### 群組喚醒設定
- 可用控制台或 `/api/socialV2/wake-config` 將指定群組設為 `mode: active`、`triggers.anyMessage: true`；其餘 triggers 保留。
- 喚醒頻率上限可喺 `qq-bridge\config.json` 嘅 `socialV2.wake.maxWakePerMinute`／`maxWakePerHour` 調整（跟實際訊息量設定，唔好過高）。
- 角色卡 `roles/<角色名>.md` 可按需要在指定群組補充「不用 @ 也可以自然搭話」之類規則。

### 新增三站分類與活動（more_sites.py 大擴充）
- **異環 everness**：全域搜尋五類 `espers/arcs/items/events/achievements`；可加類別前綴（弧盤／武器、道具／物品、活動、成就、角色）或直接打名字。支援列表（「異環 活動」44 項、弧盤 55、成就 425、道具 2785）、活動詳情（日期、說明）、弧盤效果、道具。`arcs`/`items`/`events`/`achievements` JSON 全來自 `api.everness.info/data/main/zh-Hant/<kind>.json`。URL 可貼 `/zh-Hant/arcs/fork_yuren`、`/zh-Hant/items/HunterLvExp`、`/zh-Hant/events`、`/zh-Hant/achievements`。
- **藍色星原 promilia**：16 個 catalog（`https://promilia.wiki/content/v2/catalogs/<module>.json.gz`）全接入：角色、奇波、裝備、靈子、物品、料理、成就、家園、閱讀物、副本、日渡塵影、奇波對決、教程、劇情與任務、敵人、載具；另有 `events` 用 `/events` HTML 解析 41 項活動。
  - 支援類別前綴：`角色／奇波／裝備／武器／靈子／物品／道具／料理／成就／家園／副本／敵人／載具／活動` 等；「武器」會篩 equipment 中 category=武器（27 件）。冇前綴會搜全部 catalogs（角色先試）。
  - 一般分類會用 catalog 的 summary/body/tags/facets + detailUrl 的 attributes/relations；角色繼續用原本 hero detail JSON。
  - URL 支援 `/equipment/<id>`、`/items/<id>`、`/pet/<id>`、`/hero/<id>` 明細與 `/equipment`、`/items`、`/pet`、`/events` 列表。
  - 活動：`活動`→41 項列表；`活動 花會緣結之約`→單項全文（離線靜態 HTML，不是 JSON）。
- **Silver Palace sp.everness.info**：新查 GraphQL `motive/list`（72）、`equipments`（495→同 originalId 最高稀有度共 239 個：來源 id 用 originalId，詳情要帶 rarity）、`items`（3004）、`achievementCategories`（5 類 265 成就）、`tutorialGroups`（51 教學）。可用類別前綴：角色／動機（武器）／裝備／道具／成就／教學。URL 支援 `/zhtw/motive/<id>`，列表頁 `/zhtw/equipment`、`/items`、`/achievements`、`/tutorials`。
  - **Silver Palace 網站本身沒有活動頁／活動 GraphQL**（sitemap 無 events；主頁無「活動」），所以 SP 查「活動」會回覆沒有；異環及星原的活動已加。
  - SP「武器」= 動機（motive）的類別前綴對應。
- 已改 `server.py` 的 MCP instructions 與 hoyo_database docstring，說明分類前綴與 range；`toolCallTimeoutMs` 151000→155000 觸發 DSH 熱重載（新 MCP python pid 36156），已實測 MCP `武器 見習獵人短刀`、`弧盤 勿忘傘`、`動機 鏡中你我之謎` 成功。
- 控制台「試查」提示已更新；server.mjs features 加「武器／道具／活動」；已重啟控制台 server (pid 見 status)。實測所有分類及 URL 直接 lookup：`test_categories.py`、`test_category_urls.py` 全成功（除 Silver Palace 活動 = 網站本身冇）。
- 文件：`QQbotStart\README.md`、`mai-web-mcp\README.md` 亦有追加。

### 2026-12-28：加入 ww.nanoka.cc（鳴潮）

- `hoyo_database(game="鳴潮", query=...)` 新增 Nanoka 的鳴潮資料庫（<https://ww.nanoka.cc/>）；`game` 也接受 `ww`、`Wuthering Waves`、`wuwa`。
- 可查角色（技能／共鳴鏈／共鳴迴路／推薦配裝／突破材料）、武器、聲骸、怪物、道具、合鳴套裝、成就；支援類別前綴（`角色 散华`、`武器 教学长刃`、`声骸 先锋幼岩`、`怪物 先锋幼岩`、`道具 贝币`、`合鸣 凝夜白霜`、`成就 孤鸯鸣泣之时`）。
- 也支援 `https://ww.nanoka.cc/` 及 `/character/[id]`、`/weapon/[id]`、`/echo/[id]`、`/monster/[id]`、`/item/[id]`、`/achievement` 網址；資料版本從 `https://static.nanoka.cc/manifest.json` 解析，靜態資料在 `https://static.nanoka.cc/ww/<版本>/`，快取 30 分鐘。
- `focus` 會篩選相關行；`大招`／`終結技` 對應鳴潮的「共鳴解放」。輸出轉繁體中文。
