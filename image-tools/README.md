# image-tools — 以圖搜圖 / Pixiv 發圖（qq-media tools）

2026-12-27 新增。兩個工具註冊喺 **mai-web MCP** 嘅同一個 `mcp__mai-web__` 命名空間
（避免要 DSH 重開先加到 QQ preset 白名單）：

| 工具 | 用途 |
|---|---|
| `mcp__mai-web__image_search(key, token, message_id?, url?)` | 以圖搜圖：SauceNAO（ACG/Pixiv）＋ trace.moe（動畫截圖），有 Google Vision key 就加全網結果 |
| `mcp__mai-web__pixiv_send(key, token, query?, rating="auto", count=1)` | 按群白名單喺 Pixiv 搜圖，發到本群；R18 預設用 QQ 合併轉發 |

`server.py` 本身亦係一個獨立 FastMCP server（啟動名 `qq-media`），但 DSH 現時**冇**註冊佢做獨立
server — `mai-web-mcp/server.py` 開機時用 importlib 載入並 `mcp.add_tool` 上面兩個函數。
咁樣 `qq-tool-restrict` 嘅 `mcp__mai-web__` 前綴會放行。

## 檔案

```
image-tools\
  server.py        FastMCP server / image_search + pixiv_send
  common.py        paths、media-policy / media-secrets 讀寫、agent token 驗證
  pixiv_client.py  pixivpy3 登入（refresh token 自動輪替）、搜尋、篩選、下載、壓縮
  pixiv_auth.py    CLI：start / complete / status / verify（PKCE 瀏覽器登入）
  tag_aliases.json 中文角色名 → Pixiv 日文 tag（例：流螢 → ホタル(崩壊:スターレイル)）
  README.md
```

Python 用 `D:\QQbot\QQbotStart\mai-web-mcp\.venv\Scripts\python.exe`（已裝 pixivpy3 3.7.5、Pillow 13）。

## 設定檔案（只本機、唔經 AI）

- `D:\QQbot\QQbridge\state\media-policy.json`
  ```json
  { "groups": { "100000001": {"r17": false, "r18": false}, ... },
    "privates": { "100000005": {"r17": true, "r18": false}, ... },
    "r18Forward": true }
  ```
  控制台「圖片 / Pixiv」嘅按群／按人勾選就係寫呢個檔。未勾過嘅對象預設 false，要管理員自己勾。
  `r18Forward` 預設 true：R18 用 QQ 合併轉發（群組 `send_group_forward_msg`、私聊 `send_private_forward_msg`）；R17 直接發。
- `D:\QQbot\QQbridge\state\media-secrets.json`
  ```json
  { "sauceNaoApiKey": "...", "googleVisionApiKey": "...",
    "pixiv": { "refreshToken": "...", "userId": "...", "name": "...", "updatedAt": 0 } }
  ```
  控制台只會顯示 mask（例如 `TE…7890`），唔會讀返完整 key。呢個檔內容唔會出現喺任何 MCP 工具結果。
- `pixiv-login-pending.json`：登入 start → complete 之間嘅 PKCE code_verifier（成功後刪除）。

## 控制台 UI（圖片 / Pixiv 卡）

- 每個 allowlist 群（由 bridge config `allow.groups` 取，名由 SnowLuma `get_group_list`）有兩個 checkbox：
  **R17（不露點）** 同 **R18（成人向）**。撳「儲存群組設定」寫入 policy。
- 每個 allowlist 私聊對象（由 bridge config `allow.private` 取，排除機械人自己 QQ，名由 SnowLuma `get_friend_list` 嘅 remark／nickname）都有兩個 checkbox；
  同群組共用「儲存白名單設定」按鈕，寫入 `policy.privates[QQ]`。
- 「R18 用 QQ 合併轉發」checkbox。
- SauceNAO / Google Vision API key 輸入欄（password）。只會送返 masked/有冇設定。
- Pixiv 登入：
  1. 撳「開始 Pixiv 登入」→ 開 `https://app-api.pixiv.net/web/v1/login?code_challenge=...&code_challenge_method=S256&client=pixiv-android`。
  2. 你喺新分頁自己登入 Pixiv（密碼、2FA 只喺瀏覽器，唔會經我們、AI、QQ）。
  3. 登入後瀏覽器會跳去 `pixiv://account/login?code=...`（可能顯示自訂通訊協定錯誤）— 複製成個網址，
     貼落控制台個欄位，撳「完成登入」。
  4. `pixiv_auth.py complete` 用 PKCE 嘅 code_verifier 換 `refresh_token`，寫入 media-secrets.json。
     之後每次 `auth()` 都會自動儲存輪替後嘅 refresh_token。
- 「驗證連線」call `pixiv_auth.py verify`（會做一次 auth refresh；同時更新 token）。

## qq-bridge 新增 endpoint

`POST /api/socialV2/send-image`（支援 `group:QQ` 同 `private:QQ`）：

```json
{ "key": "group:100000001", "rating": "r18", "caption": "optional",
  "images": [ {"data": "<base64 jpeg>", "mimeType": "image/jpeg"} ] }
```

- 需 `x-agent-token`（同 key 對應嘅會話 token）；只喺 reserved2 模式。
- 群組檢查 `state/media-policy.json` 的 `groups[gid][rating] === true`；私聊檢查 `privates[QQ][rating] === true`，否則 403。
- `rating === 'r18'` 時如果 `r18Forward !== false`：群組用 `send_group_forward_msg`、私聊用 `send_private_forward_msg`，node content 係 text＋image base64。
  其他情況：群組 `send_group_msg`、私聊 `send_private_msg`（text/reply/image segments）。
- 成功後寫入 `recentMessages`（isSelf），更新 `lastActionAt`，跟 send 次數限流（maxSendPerMinute/maxSendPerHour）。
- `readBody` 改為可傳 maxBytes（此 route 30MB），其他 route 仍 1MB。
- `appendSocialV2Message` 新增 `replyToMessageId` 欄（由 event message 的 `reply` segment 抽 id），
  令 `image_search` 可以「用戶引用一張圖 → 傳引用那條 messageId → 跟 replyToMessageId 搵原圖」。
- 相關改動備份：`QQbotStart\backups\bridge.js.20261227-183621.pre-image.bak`。

## image_search 詳情

1. 驗證 `key` + `token` 對 `state/social-v2.json` 的 `agentToken`（hmac compare）。
2. 由 `/api/socialV2/recent` 搵目標訊息：
   - 指定 `message_id`（messageId 或 seq）→ 有圖就直接用；冇圖但有 `replyToMessageId` → 用被引用嘅有圖訊息。
   - 唔指定 → 最新一條有圖或引用有圖嘅訊息。
   - 或者傳公開 `url`。
3. 由 `/api/images/message` 拎 base64 bytes。**動圖 GIF 如果 SnowLuma 冇 ffmpeg 壓縮會拎唔到 bytes**（現時如此），
   會回覆錯誤提示。
4. 並行 SauceNAO + trace.moe；`googleVisionApiKey` 有設定才加 Google Vision Web Detection。
   - SauceNAO 用 `POST https://saucenao.com/search.php` multipart `file` + `api_key`, `output_type=2`, `db=999`, `numres=6`。
   - trace.moe `POST https://api.trace.moe/search?anilistInfo&cutBorders`（免費、免 key）。
   - SauceNAO 結果會再按相似度排序，第 1 條標明【最高】及相似度百分比，Pixiv 結果附 `https://www.pixiv.net/artworks/<id>` 連結；
     回傳末尾有上報規則：最高分候選唔論幾低都要照報，低分要講明屬低可信度候選，唔可以收埋。
5. 結果 cap 6000 字。

## pixiv_send 詳情

- `rating='auto'`：目前群組／私聊白名單有 r18 → 用 r18，否則有 r17 → 用 r17；都冇就拒絕。
- `query` 空／「澀圖」等 → 用 Pixiv ranking（r18: `day_r18`；r17: `day`）。
- 有 query → 先搜原詞，再試 `tag_aliases.json` 嘅日文 tag；R18 唔夠結果會試 `query + ' R-18'`。
  `search_illust(search_target='partial_match_for_tags', sort='date_desc')`。
- 過濾：`x_restrict==1` 為 R18，`x_restrict==0` 為 R17；一律排除 `x_restrict==2`（R-18G）同 BLOCK_TAGS
  （loli / shota / ロリ / ショタ / child / underage / 小学生…）同 GORE_TAGS。
- R17 優先有 `SUGGESTIVE_TAGS`（水着、下着、セクシー等）嘅圖，再按人氣隨機抽。
- 下載 `image_urls.original/large`（需要 Referer https://www.pixiv.net/），Pillow resize max 1280、JPEG 壓縮到 ≤1.8MB。
- 多頁作品（Pixiv `page_count > 1`）：每個作品會再用 `illust_detail(id)` 攞 `meta_pages`，**所有分頁都會下載同發送**（每幅最多 12 頁）；
  例如 2 頁作品會兩張都發。搜尋結果本身只帶封面，所以唔可以只用 `image_urls`。
- bridge 每次最多收 4 張，`pixiv_send` 會自動每 4 張分批發；`count` 係作品數（1–2 幅），唔係圖片張數。
- 發送 via bridge `/api/socialV2/send-image`；caption = `《title》 — author — https://www.pixiv.net/artworks/<id>`（連作品連結一齊發；
  太長時只保留連結，避免 bridge 截 300 字時截走連結）。
- 回傳標題/作者/Pixiv ID/連結（short）；提示已連連結發到本群，模型自然講一句收尾即可。

## 已知限制 / 未實測

- 未有 SauceNAO key 前 `image_search` 會顯示「未設定 API key」；trace.moe 已實測成功。
- 未登入 Pixiv 前 `pixiv_send` 會叫你去控制台登入（已實測得到正確提示）。
- **R18 合併轉發 / 真正發圖在用戶完成登入／勾選白名單後先會真實行到**；未實際發過群訊息，
  如 OneBot node 格式有差異，睇 `state\bridge.log` 嘅 `[image]` 行。
- Google Vision 未設 key 前唔會叫；設定後用 Web Detection API，按 GCP 收費（有免費額度）。
- SauceNAO 免費帳戶有 quota（見官網）；用爆會回錯誤信息。
