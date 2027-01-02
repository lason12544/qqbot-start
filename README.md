# QQbotStart — 本機 QQ Bot 控制台

本文件提供繁體中文（書面語）與英文兩個版本。  
This file contains both Traditional Chinese (formal written Chinese) and English versions.

---

## 繁體中文（書面語）

### 簡介

QQbotStart 是一套 Windows 本機控制台，用於管理 **SnowLuma（OneBot v11）→ qq-bridge → DeepSeek Harness（DSH）** 的啟動、健康檢查、日誌與模型設定。此外，本專案提供以圖搜圖、Pixiv 發圖，以及米遊與《鳴潮》（Nanoka `ww.nanoka.cc`）資料站查詢的 MCP 工具。

本專案只包含本機控制台與工具程式碼，不包含 SnowLuma、qq-bridge、DeepSeek Harness 等第三方軟體；這些軟體需要另行安裝及設定。

### 專案內容

```text
server.mjs                 控制台、服務監控、本機反向代理與設定 API
public/index.html          控制台網頁
image-tools/               以圖搜圖（SauceNAO、trace.moe、可選 Google Vision）與 Pixiv 發圖
mai-web-mcp/               公開網頁、米遊圖鑑、鳴潮 Nanoka 與其他資料站查詢 MCP（包含 local_mai-web MIT plugin）
Start-QQBot*.cmd / .ps1    本機啟動腳本
Stop-QQBot*.cmd / .ps1     停止腳本
settings.example.json      設定範本（請複製為 settings.json 後修改）
requirements.txt           Python 套件
```

### 系統需求與第三方元件

- **作業系統**：Windows 10／11（64 位元）。
- **Node.js**：建議使用 Node.js 22 以上版本。若使用 SnowLuma 2.4.2，請依其 `package.json` 要求使用 Node.js 24.22.1 以上版本。
- **Python**：建議使用 Python 3.11 以上版本（本專案在 Python 3.13 環境測試）。
- **SnowLuma**：請自行至官方專案安裝並登入，開啟 OneBot **HTTP API**（預設連接埠 3000）及 **WebSocket 服務端**（預設連接埠 3001）。
  <https://github.com/SnowLuma/SnowLuma>
- **qq-bridge**：請自行 clone 或安裝上游專案：<https://github.com/Derpyu520/qq-bridge>。此專案採用 PolyForm Noncommercial License 1.0.0，本儲存庫不包含其原始碼。
- **DeepSeek Harness（DSH）Desktop**：請自行安裝；本控制台會依設定路徑啟動程式。

### 安裝

1. 取得本專案並進入專案目錄。
2. 在 `mai-web-mcp\` 建立 Python 虛擬環境並安裝套件：

   ```powershell
   python -m venv mai-web-mcp\.venv
   mai-web-mcp\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. 依上一節安裝 SnowLuma、qq-bridge 及 DeepSeek Harness。
4. 複製 `settings.example.json` 為 `settings.json`，並填入實際路徑：

   - `snowlumaDir`：SnowLuma 安裝目錄。
   - `bridgeDir`：qq-bridge 目錄。
   - `dshExe`：DeepSeek Harness 執行檔路徑。
   - `dshProfileDir`：DSH profile 目錄（預設為目前 Windows 使用者家目錄下的 `.dsh\profiles\desktop`）。
   - `expectedBotQQ`：預期登入的 bot QQ 號。
   - `watchGroup`（可選）：控制台「測試 Bot」狀態要顯示的群組喚醒狀態；留空時會使用 `qq-bridge\config.json` 中第一個允許的群組。

5. 依 qq-bridge 上游文件建立 `qq-bridge\config.json`（可使用上游的 `config.example.json` 作為範本），至少設定下列項目：

   - `snowluma.httpUrl`、`snowluma.wsUrl`、`snowluma.accessToken`
   - `ownerQQ`、`allow.groups`、`allow.private`
   - `dsh` 連線設定、`socialV2.agentPreset` 等

6. 圖片與 Pixiv 功能設定：

   - 控制台「圖片 / Pixiv」頁面可設定按群組、按個人的 R17／R18 白名單，以及 R18 合併轉發。
   - SauceNAO／Google Vision API key 與 Pixiv refresh token 只會儲存在 `qq-bridge\state\media-secrets.json`，本儲存庫不會包含這些資料。
   - Pixiv 登入可在控制台使用「一鍵瀏覽器登入」或手動 PKCE 流程；詳見 [image-tools/README.md](image-tools/README.md)。

7. DSH 的 MCP 設定：

   在 DSH profile 的 `cordis.patch.yml` 中加入名為 `mai-web` 的 MCP 伺服器，使用 stdio 傳輸，執行上面建立的 `.venv\Scripts\python.exe` 與 `mai-web-mcp\server.py`。詳細工具說明與設定方式請見 [mai-web-mcp/README.md](mai-web-mcp/README.md)。`image-tools` 的 `image_search` 與 `pixiv_send` 會經由 `mai-web-mcp\server.py` 註冊到 `mcp__mai-web__` 命名空間。

### 啟動

雙擊 `Start-QQBot.cmd`，或雙擊 `Start-QQBot-WithDSH.cmd` 一併啟動 DSH，然後開啟 <http://localhost:3199/>。

控制台主要 API：

- `GET /api/status`：查詢服務狀態。
- `POST /api/action`：執行服務動作，例如  
  `{ "action": "start|stop|restart", "target": "all|qq|snowluma|bridge|dsh" }`
- `GET /api/media/config`、`POST /api/media/policy`、`POST /api/media/secrets`、`POST /api/media/image-search`
- `GET /api/model`、`POST /api/model`
- Pixiv 登入：`POST /api/pixiv/login/start`、`POST /api/pixiv/login/browser`、`POST /api/pixiv/login/complete`、`POST /api/pixiv/verify`

### 以圖搜圖與 Pixiv 發圖

- `image_search`：SauceNAO 結果會依相似度排序，最高分候選（包含相似度百分比）無論分數高低都會列出；Pixiv 結果會附上作品連結。另有 trace.moe（動畫截圖比對），若設定 Google Vision key 也會加入全網搜圖結果。
- `pixiv_send`：會依群組或個人的 R17／R18 白名單檢查權限；`rating="auto"` 會選擇該對象已開放的最高級別。
  - 每幅作品會透過 `illust_detail` 取得所有分頁（每幅作品最多 12 頁），不會只發送封面。
  - 每幅作品只計入一個 `count`（可選 1 至 2 幅作品）；總圖片超過 4 張時會自動分批發送。
  - 發送時會在 QQ 訊息或合併轉發中附上作品標題、作者，以及 `https://www.pixiv.net/artworks/...` 連結。
- 詳細設定、限制與 API 說明請見 [image-tools/README.md](image-tools/README.md)。

### 按群／按人設定（人設與回覆頻率）

控制台的「按群／按人設定」卡片可為每個允許的群組或私聊獨立設定：

- **人設**：跟隨全域、不使用人設，或指定某個 `roles/<名稱>.md` 人格卡。
- **回覆頻率**（群組）：活躍模式（每則訊息都喚醒）、潛水模式（按 @、名字、提問、拍一拍、觸發詞或普通訊息機率喚醒）、普通訊息機率與合批等待時間。私聊每則訊息都會喚醒，因此不提供這些選項。
- **上限**：喚醒上限（每分鐘／每小時）與發送上限（每分鐘／每小時）。留空表示跟隨 `config.json` 的全域設定，`0` 表示不限制。

這些設定由控制台專用 API 管理，AI 工具無法修改；人設與上限儲存在 `qq-bridge\state\conversation-overrides.json`，不會因重設二代狀態而被清除。詳細 API 與注意事項請見 [image-tools/README.md](image-tools/README.md) 及 qq-bridge 的 `/api/socialV2/conversation-settings` 端點。

### 私隱與安全

- `settings.json`、`config.json`、`state/`、`logs/`、`backups/`、`media-secrets.json` 以及所有 token／cookie 都已列於 `.gitignore`。**請勿為了方便而使用 `git add -f` 將它們加入版本控制。**
- 如果曾經提交密鑰，之後刪除 commit 並不足夠；必須立即更新相關 token／key（SnowLuma access token、qq-bridge console token、會話 agent token、SauceNAO／Google Vision key、Pixiv refresh token）。
- 控制台預設只綁定 `127.0.0.1`，請勿直接暴露到公網。

### 第三方聲明

- `qq-bridge`：Copyright 2026 Derpyu520 and qq-bridge / QSH contributors，PolyForm Noncommercial License 1.0.0（本儲存庫未包含其原始碼）。
- SnowLuma：由 SnowLumaDevs 提供，受其 EULA／授權條款約束（本儲存庫未包含其軟體或二進位檔）。
- `mai-web-mcp/original`：local_mai-web plugin，其 manifest 標示為 MIT；`more_sites.py` 等擴充檔案亦保留原本出處說明。
- 本儲存庫內的原創程式碼授權由作者自行決定；如需公開，可自行加入合適的 `LICENSE`。

---

## English

### Overview

QQbotStart is a local Windows dashboard for managing a **SnowLuma (OneBot v11) → qq-bridge → DeepSeek Harness (DSH)** stack: service startup, health checks, logs, and model selection. It also includes MCP tools for reverse image search, Pixiv image delivery, and game database lookups (including Wuthering Waves via Nanoka `ww.nanoka.cc`).

This repository contains only the local dashboard and tool source code. Third-party software such as SnowLuma, qq-bridge, and DeepSeek Harness is **not** included and must be installed and configured separately.

### Repository layout

```text
server.mjs                 Dashboard, service supervisor, local reverse proxy, and settings API
public/index.html          Dashboard web UI
image-tools/               Reverse image search (SauceNAO, trace.moe, optional Google Vision) and Pixiv delivery
mai-web-mcp/               MCP tools for public web pages, game databases (including Wuthering Waves / Nanoka), and reference sites (includes local_mai-web MIT plugin)
Start-QQBot*.cmd / .ps1    Local launcher scripts
Stop-QQBot*.cmd / .ps1     Stop scripts
settings.example.json      Settings template (copy to settings.json and edit)
requirements.txt           Python dependencies
```

### Requirements and third-party components

- **Operating system:** Windows 10/11 (64-bit).
- **Node.js:** Node.js 22 or newer is recommended. SnowLuma 2.4.2 requires Node.js 24.22.1 or newer according to its `package.json`; follow SnowLuma's requirements.
- **Python:** Python 3.11 or newer is recommended (tested on Python 3.13).
- **SnowLuma:** Install and sign in from the official project, and enable the OneBot **HTTP API** (default port 3000) and **WebSocket server** (default port 3001).
  <https://github.com/SnowLuma/SnowLuma>
- **qq-bridge:** Clone or install the upstream project from <https://github.com/Derpyu520/qq-bridge>. It is licensed under the PolyForm Noncommercial License 1.0.0; this repository does not include its source code.
- **DeepSeek Harness (DSH) Desktop:** Install it separately. The dashboard launches it using the configured executable path.

### Installation

1. Clone this repository and enter the project directory.
2. Create a Python virtual environment under `mai-web-mcp\` and install the dependencies:

   ```powershell
   python -m venv mai-web-mcp\.venv
   mai-web-mcp\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. Install SnowLuma, qq-bridge, and DeepSeek Harness as described above.
4. Copy `settings.example.json` to `settings.json` and set the actual paths:

   - `snowlumaDir`: SnowLuma installation directory.
   - `bridgeDir`: qq-bridge directory.
   - `dshExe`: path to the DeepSeek Harness executable.
   - `dshProfileDir`: DSH profile directory (defaults to `.dsh\profiles\desktop` under the current Windows user profile).
   - `expectedBotQQ`: expected bot QQ account.
   - `watchGroup` (optional): group whose wake status is shown in the dashboard's **Test Bot** status; leave empty to use the first allowed group in `qq-bridge\config.json`.

5. Create `qq-bridge\config.json` according to the upstream qq-bridge documentation (the upstream `config.example.json` can be used as a template). At minimum, configure:

   - `snowluma.httpUrl`, `snowluma.wsUrl`, `snowluma.accessToken`
   - `ownerQQ`, `allow.groups`, `allow.private`
   - DSH connection settings, `socialV2.agentPreset`, etc.

6. Image and Pixiv features:

   - The **Images / Pixiv** page in the dashboard configures per-group and per-person R17/R18 whitelists and R18 forwarded delivery.
   - SauceNAO and Google Vision API keys and the Pixiv refresh token are stored only in `qq-bridge\state\media-secrets.json`; they are never included in this repository.
   - Pixiv login is available from the dashboard using one-click browser login or the manual PKCE flow. See [image-tools/README.md](image-tools/README.md) for details.

7. DSH MCP configuration:

   Add an MCP server named `mai-web` to the DSH profile's `cordis.patch.yml` using the stdio transport, launching the `.venv\Scripts\python.exe` created above with `mai-web-mcp\server.py`. See [mai-web-mcp/README.md](mai-web-mcp/README.md) for tool details and configuration. The `image_search` and `pixiv_send` tools from `image-tools` are registered under the `mcp__mai-web__` namespace through `mai-web-mcp\server.py`.

### Running

Double-click `Start-QQBot.cmd`, or `Start-QQBot-WithDSH.cmd` to start DSH as well, then open <http://localhost:3199/>.

Main dashboard APIs:

- `GET /api/status`: service status.
- `POST /api/action`: service actions, for example  
  `{ "action": "start|stop|restart", "target": "all|qq|snowluma|bridge|dsh" }`
- `GET /api/media/config`, `POST /api/media/policy`, `POST /api/media/secrets`, `POST /api/media/image-search`
- `GET /api/model`, `POST /api/model`
- Pixiv login: `POST /api/pixiv/login/start`, `POST /api/pixiv/login/browser`, `POST /api/pixiv/login/complete`, `POST /api/pixiv/verify`

### Reverse image search and Pixiv delivery

- `image_search`: SauceNAO results are sorted by similarity. The top candidate, including its similarity percentage, is always reported regardless of how low the score is; Pixiv results include the artwork link. trace.moe is used for anime screenshot matching, and Google Vision is added when a key is configured.
- `pixiv_send`: checks the per-group or per-person R17/R18 whitelist; `rating="auto"` selects the highest rating allowed for the destination.
  - Every artwork is resolved through `illust_detail` so all pages are fetched and sent (up to 12 pages per artwork), rather than sending only the cover.
  - Each artwork counts as one item of `count` (1–2 artworks). If there are more than 4 images in total, they are automatically sent in batches.
  - Sent QQ messages or forwarded messages include the artwork title, author, and the `https://www.pixiv.net/artworks/...` link.
- See [image-tools/README.md](image-tools/README.md) for detailed configuration, limitations, and API notes.

### Per-conversation settings (persona and reply frequency)

The dashboard's **Per-group / per-person settings** card lets you configure each allowed group or private conversation independently:

- **Persona:** follow the global default, disable persona for this conversation, or select a specific `roles/<name>.md` persona card.
- **Reply frequency** (groups): active mode (wake on every message), diving mode (wake on @ mentions, name, questions, pokes, keywords, or the ordinary-message probability), ordinary-message probability, and batching delay. Private chats wake on every message, so these options are not available there.
- **Limits:** wake limits (per minute / per hour) and send limits (per minute / per hour). Leave a field empty to follow the global setting in `config.json`; `0` means unlimited.

These settings are managed through a dashboard-only API and cannot be changed by AI tools. Persona choices and limits are stored in `qq-bridge\state\conversation-overrides.json` and are preserved when the social V2 state is reset. See [image-tools/README.md](image-tools/README.md) and the qq-bridge `/api/socialV2/conversation-settings` endpoint for details.

### Privacy and security

- `settings.json`, `config.json`, `state/`, `logs/`, `backups/`, `media-secrets.json`, and all tokens/cookies are already listed in `.gitignore`. **Do not use `git add -f` to add them back.**
- If a secret has ever been committed, deleting the commit is not enough: immediately rotate the affected token/key (SnowLuma access token, qq-bridge console token, session agent token, SauceNAO/Google Vision keys, Pixiv refresh token).
- The dashboard binds to `127.0.0.1` by default; do not expose it directly to the public internet.

### Third-party notices

- `qq-bridge`: Copyright 2026 Derpyu520 and qq-bridge / QSH contributors, PolyForm Noncommercial License 1.0.0 (source code is not included in this repository).
- SnowLuma: provided by SnowLumaDevs and subject to its EULA/license terms (this repository does not include its software or binaries).
- `mai-web-mcp/original`: local_mai-web plugin, marked MIT in its manifest; extensions such as `more_sites.py` retain their original attribution notices.
- The license for the original code in this repository is left to the author; add an appropriate `LICENSE` file if you plan to publish it.


## 2026-12-29 21:30 — ComfyUI 畫圖接入（QQ 工具 + 控制台）

- 新增 `image-tools/comfy_client.py`（ComfyUI API 封裝：自動啟動隱藏進程、上傳參考圖、組 API 工作流、輪詢結果）、`image-tools/comfy_cli.py`（控制台用 CLI）。模式：`qwen_edit`（Qwen-Image 2.1 Turbo，人設圖→新場景，SFW/擦邊）、`sdxl`（WAI-NSFW-Illustrious，可帶 IP-Adapter 參考圖，r18）、`z_image`（純文字）。
- 新 MCP 工具 `comfy_draw(key, token, prompt, mode, rating, message_id, url, pixiv_id, pixiv_query, aspect)`（`mcp__mai-web__` 命名空間）：參考圖可來自群友訊息圖、URL、Pixiv 作品 id 或搜尋詞（沿用 BLOCK_TAGS／R-18G 過濾）；先回「已受理」，背景單 worker 排隊（上限 4），完成後經 bridge `send-image` 發圖並附 Pixiv 連結；失敗會發文字提示。R17/R18 按群／按人白名單；未成年／學生字眼一律拒絕。
- 控制台新增「AI 畫圖（ComfyUI）」卡片與 `/api/comfy/status|start|stop|generate`。`settings.json` 可選 `comfyDir`、`comfyUrl`、`comfyAutoStart`（預設 `E:\AItools\comfyui`、`http://127.0.0.1:8188`、自動啟動）。
- 實測：三模式約 12–30 秒；控制台人設圖、Pixiv 搜尋參考、學生字眼拒絕；MCP 工具端到端發圖到私聊成功。

## ComfyUI drawing (2026-12-29)

`image-tools/comfy_client.py` + MCP tool `comfy_draw` let QQ users send a character sheet (or ask the bot to fetch a Pixiv reference) and get a new image from a local ComfyUI (Qwen-Image edit / SDXL Illustrious + IP-Adapter / Z-Image). Jobs are queued one at a time and the result is sent through the bridge, honoring the per-group/per-user R17/R18 whitelist; minors-related terms are rejected and only adult fictional characters are drawn. The dashboard has an "AI 畫圖（ComfyUI）" card (`/api/comfy/*`). Optional `settings.json` keys: `comfyDir`, `comfyUrl`, `comfyAutoStart`.


## 2026-12-31 17:30 — 語音聲線（TTS）接入

- 新 MCP 工具 oice_say(key, token, text, voice)：文字 → 語音 → bridge 既有 send-voice 發出（需 reserved2、tools.sendVoice、voice.enabled；已在 config.json 啟用並調為 3/分鐘、30/小時）。語音暫存檔發完即刪。
- 引擎：Edge-TTS（現成粵／普／日／英聲線，免模型）與 GPT-SoVITS api_v2（以參考音檔克隆，例如鳴潮愛彌斯；需自行安裝並啟動，網站填參考音檔路徑與文字）。
- 控制台新增「語音聲線（TTS）」卡片與 `/api/voice/*`：聲線增刪、Edge 聲線選擇、語速／音調、預設聲線、全局開關、按群／按人開關與聲線、試聽。設定存 `voice-config.json`（image-tools/voice_client.py、oice_cli.py）。
- 實測：38 個 Edge 聲線列出、試聽成功、oice_say 實發私聊語音成功。GPT-SoVITS 後端尚未安裝，只有程式接口。


### Voice (TTS), 2026-12-31

MCP tool `voice_say` + dashboard card `語音聲線（TTS）`: Edge-TTS voices or GPT-SoVITS clones (reference clip), per-voice rate/pitch, default voice, global and per-conversation switches, preview. Audio is delivered through the bridge `send-voice` endpoint. Config: `voice-config.json`.



## 2026-12-31 17:40 — 愛彌斯聲線（GPT-SoVITS）

- 安裝 GPT-SoVITS v2pro-20250604-nvidia50 整合包到 `E:\AItools\GPT-SoVITS`（SHA256 已核對），`tts_infer.yaml` 的 custom 改用 v2ProPlus 預訓練模型（原檔備份 `tts_infer.yaml.bak`）。
- 參考音檔取自 HuggingFace 資料集 `XRailgunX/Aemeath-Audio-Dataset`（來源 Wuthering Waves Wiki）的成年愛彌斯語音 `zh_vo_MAIN_YHX_6_25`（6.7 秒），轉成 `voice-refs/aemeath_ref.wav`；GPT-SoVITS 要求參考音檔 3–10 秒。
- `voice_client`：用克隆聲線時自動隱藏啟動 `api_v2.py`（約 70 秒），失敗時改用 `fallbackVoice`（Edge）。預設聲線改為 `aemeath`。
- 控制台加 GPT-SoVITS 狀態與啟停按鈕（`/api/voice/sovits`）。
- 實測：首次合成 46 秒（載入模型），之後約 1.5 秒一句；`voice_say` 實發私聊成功。
- 注意：`voice-refs/` 是遊戲音檔，不放進 GitHub。

### Aemeath voice

Optional GPT-SoVITS (api_v2) clone voice. Put a 3–10 s reference clip in `voice-refs/` (not included; game audio) and fill its transcript on the dashboard.



## 2026-12-31 18:30 — 畫圖色調修正、隊列顯示、多角色 Pixiv 參考

- 色調：SDXL＋IP-Adapter 原本用 weight 0.7、linear、全程套用、cfg 6，參考圖嘅色彩被過度套用，出現爆色／霓虹色。改為 weight 0.45、ease out、只作用前 80% 步數、cfg 5；多張參考時 SDXL 唔再用 IP-Adapter（佢會將幾張圖混成一個人）。
- 多角色：comfy_draw 嘅 `pixiv_query` 可用「、」「|」分隔，每個角色各搜一張（最多 4 張），Qwen 編輯會逐張標明 `<imageN> is 角色名` 並要求每人保留自己嘅外觀。參考圖揀選會避開學校題材、CP／多人圖同擦邊圖。參考圖改喺背景搵，工具即刻回覆。
- 隊列：新 `comfy-jobs.json` 記錄 QQ 同控制台嘅畫圖工作（排隊中／搵參考圖／畫緊／完成／失敗）；控制台 AI 畫圖卡片新增「畫圖隊列」（`/api/comfy/jobs`，每 5 秒更新）。
- 實測：同一參考圖三組參數對比，新參數色彩正常；控制台與 QQ 私聊各畫一張「芙寧娜、流螢」雙人圖成功。

### Drawing fixes (2026-12-31)

SDXL IP-Adapter weight lowered (0.45, ease out, end 0.8, cfg 5) to stop colour burn. `pixiv_query` accepts several characters separated by 、 or |, one reference each. The dashboard shows the drawing queue (`/api/comfy/jobs`, `comfy-jobs.json`).



## 2027-01-01 — 控制台分頁／折疊、勾選白名單、SnowLuma 自動登入

- 分頁：頂部導覽列分成「總覽／聊天與白名單／圖片·畫圖·語音／模型／插件·MCP／qq-bridge 控制台／SnowLuma／日誌」，可用網址 `#chat` 這類 hash 直接開某頁，並記住上次的頁面。每張卡片可點標題折疊，狀態記在 localStorage；導覽列有「全部收合／全部展開」。
- qq-bridge 控制台與 SnowLuma WebUI 現在是導覽列的兩個分頁（用原本的 3201／3202 代理內嵌），不必另開。
- 白名單勾選：新卡片「AI 聊天白名單」經 `/api/qq/contacts` 向 SnowLuma 取全部好友與群（含備註、人數），可搜尋、全選／取消可見、只看已勾選；按「儲存白名單」經 `/api/qq/whitelist` 寫回 bridge（立即生效）。不在清單內但已在白名單的號碼會保留，管理員 QQ 與 deny 名單不變。
- SnowLuma 免密碼：SnowLuma 只存密碼雜湊，session token 放在記憶體與瀏覽器 localStorage（`snowluma_token`）。在「SnowLuma」分頁填一次密碼後，密碼存本機 `snowluma-auth.json`（已加入 .gitignore），3202 代理提供 HTML 時自動登入並注入 token。密碼錯誤會停止自動重試 10 分鐘，避免觸發 SnowLuma 連錯 5 次鎖 15 分鐘；若帳號開了 2FA 則無法自動登入。

### Dashboard pages (2027-01-01)

Tabbed dashboard with collapsible cards, checkbox whitelist picker (friends and groups read from SnowLuma), and SnowLuma WebUI auto-login via the local proxy (password stored in `snowluma-auth.json`, git-ignored).



## 2027-01-01 19:30 — Kiro 消失修正、備用模型（failover）

- Kiro 消失：控制台每次重啟時 bridge 還沒上線，第一次抓 DSH 模型目錄失敗後沒人再刷新，所以 `/api/status` 只剩 `cordis.patch.yml` 的 provider。現在啟動後前 2 分鐘每 5 秒、之後每 30 秒刷新目錄，取不到時保留上一份有效目錄。
- 備用模型：`config.json` 的 `dsh.fallbacks`（最多 5 個 `{provider, model}`）與 `dsh.retryPrimaryMinutes`（預設 10）。主模型 selectModel 失敗，或回合報「不可用／限流／逾時／5xx／憑據失效」一類錯誤時，bridge 依序切到下一個備用；一次故障 20 秒內只切一次；停留超過設定分鐘後下一條訊息試回主模型。內容審查（data_inspection 等）與上下文過長不切換。主模型與備用都會保留各自的 effort 降級（先帶後不帶）。
- 控制台「模型」分頁新增「備用模型」：顯示目前用主模型還是備用、可增刪、上移排序、設定停留分鐘（`/api/model/fallbacks`，由你自己選）。
- 測試：隔離 harness `test_failover.mjs`（主模型失敗落到備用、503 觸發切換、審查類錯誤不切、防抖、超時試回主模型、全部失敗回 failed）全過；原有 reply-wait、禁言、角色注入測試全過。

### Fallback models (2027-01-01)

`dsh.fallbacks` in the bridge config lists backup provider/model pairs; the bridge switches when selectModel fails or a turn errors with unavailable/rate-limit/timeout/5xx, and retries the primary after `dsh.retryPrimaryMinutes`. Configure them on the dashboard's Model tab.



## 2027-01-01 20:00 — 搜尋修復、換模型免重啟

- 網頁搜尋：`web_search` 的 Bing RSS 一直回 0 筆。原因是 Bing 把 `safeFetch` 預設的完整假 Chrome UA 當機器人，回一般網頁而不是 RSS；簡短 `Mozilla/5.0` 正常回 RSS。`safe-fetch.js` 新增 `opts.userAgent`，Bing RSS 改用簡短 UA，實測回 8 筆。DeepSeek 搜尋端點仍是 HTTP 401（DSH 帳號的搜尋端點不可用），所以目前實際走 Bing。
- 換模型免重啟：bridge 新增 `POST /api/dsh/model`，只寫 config.json 與記憶體、遞增 epoch，已有會話下一條訊息重新 selectModel。控制台「儲存並套用」先試熱套用（約 50 毫秒，bridge PID 不變），失敗或舊版 bridge 才走原本的重啟流程。主模型會自動從備用清單移除。

### Search fix and hot model switch (2027-01-01)

Bing RSS needs a short User-Agent (the full fake-Chrome UA is served an HTML page), so `safeFetch` accepts `opts.userAgent`. The bridge exposes `POST /api/dsh/model` and the dashboard applies model changes without restarting the bridge.


## 2027-01-01 — 整合 qq-bridge、Google 搜尋

- **整合**：qq-bridge 原始碼現在放在倉庫的 `qq-bridge/` 子目錄（保留 PolyForm Noncommercial 授權與 `NOTICE.md`；上游 `Derpyu520/qq-bridge` 已封存，不會再有更新）。控制台預設從 `./qq-bridge` 啟動它；已有獨立安裝的人仍可在 `settings.json` 填 `bridgeDir` 覆蓋。安裝步驟：`cd qq-bridge && npm install`，把 `config.example.json` 複製成 `config.json`，其餘照原本的啟動方式。SnowLuma 因含專有原生元件與非商業授權，不放進倉庫，仍需自行下載。
- **授權後果**：qq-bridge 採 PolyForm Noncommercial，所以整個倉庫只可個人／非商業使用，不可商用。
- **搜尋**：`web_search` 依序使用 Tavily → HasData → DeepSeek → Bing。Tavily 每月 1,000 次免費（不需綁卡）；HasData 每月約 100 次免費（每次扣 10 credits，未用完不累積）。兩者的金鑰在控制台「圖片 · 畫圖 · 語音」分頁的 API Key 區填寫，存於 `state/media-secrets.json`。未設定金鑰、本月額度用完（Tavily 回 432／433／402，HasData 回 402／429）或結果為空時，自動換下一家；額度用完的旗標存於 `state/search-exhausted.json`，至下月 1 日前直接跳過，換新金鑰會自動清除。Google Custom Search JSON API 已不對新客戶開放並於 2027-01-01 終止，因此不支援。

### Integrated qq-bridge and Google search (2027-01-01)

The qq-bridge source now lives in `qq-bridge/` (PolyForm Noncommercial; the upstream is archived). The dashboard starts `./qq-bridge` by default, and `bridgeDir` in `settings.json` still overrides it. Install with `cd qq-bridge && npm install` and copy `config.example.json` to `config.json`. Because of the license the whole repository is non-commercial. SnowLuma is not bundled (proprietary native components). `web_search` tries Tavily, then HasData, then DeepSeek, then Bing. Keys are entered on the dashboard and stored in `state/media-secrets.json`; a provider that reports an exhausted quota is skipped until the first of next month (`state/search-exhausted.json`). Google's Custom Search JSON API is closed to new customers and ends on 2027-01-01, so it is not supported.


## 2027-01-01 21:30 — 網站找角色聲線（HuggingFace）

- 控制台「語音聲線」卡片新增「找角色聲線」：輸入角色名 → 搜尋 HuggingFace 上的語音資料集（顯示下載數與授權；需登入授權的會停用）→ 列出幾句附文字稿的樣句，可直接試聽 → 按「用這句建立聲線」會下載、用 ffmpeg 轉成 32 kHz 單聲道 wav（自動檢查 3–10 秒），存到 `voice-refs/` 並加進聲線清單（GPT-SoVITS 克隆，附來源與授權記錄）。
- 只用 HuggingFace datasets-server（免登入）；資料集若沒有文字稿欄位、音檔不能讀取或超出掃描上限會說明原因，不硬湊。音檔是遊戲原聲資料，只存本機，`voice-refs/` 已在 .gitignore。
- 後端 `image-tools/voice_hunt.py`、CLI 指令 `hunt-search / hunt-clips / hunt-preview / hunt-build`、API `/api/voice/hunt/*`。
- 實測：搜 Furina 找到 4 個資料集；Genshin-Furina-Chinese 取樣、試聽、建立聲線並用 GPT-SoVITS 合成成功（wav，約 5 秒）；缺文字稿或超出掃描上限的資料集會明確報錯。測試聲線已刪除。

### Voice finder (2027-01-01)

The voice card can search HuggingFace for character voice datasets (license shown, gated sets disabled), preview sample lines with transcripts, and build a GPT-SoVITS reference voice from one clip (ffmpeg to 32 kHz mono wav, 3-10 s enforced). Audio stays in `voice-refs/` (git-ignored); check the dataset license yourself.



## 2027-01-01 22:20 — 找聲線：角色別名、遊戲語音集按角色篩選

- 搜尋會把中文名轉英文別名（流螢 → Firefly），並連同遊戲名（starrail、genshin、wuthering 等）一起搜；資料集多半以遊戲命名而不是角色名，之前只搜角色名所以搜不到流螢。角色專屬資料集標 ★ 排前面。
- 遊戲語音集（例如 `simon3000/starrail-voice`，23,000 筆下載、多角色多語言）現在按 `speaker` 欄位和所選語言篩選出該角色的台詞。HuggingFace 第一次篩選某資料集會先建索引（HTTP 503，約 20–60 秒），程式會等待並重試；樣句取得後存成參考音檔。
- 過濾遊戲佔位符（{NICKNAME} 之類）、語言不符的句子與 3–10 秒以外的音檔。建立聲線的 ID 改用角色英文別名。網頁新增語言下拉。
- 實測：流螢 → starrail-voice 取中文樣句 16 句、下載轉檔 4.6 秒、用 GPT-SoVITS 合成成功（wav）；日文、英文也取得正確語言；測試聲線已刪除。

### Voice finder update

CJK names are mapped to English aliases and game names are searched too. Multi-character game datasets are filtered by the speaker column and chosen language. The first filter on a dataset may wait 20-60 s while HuggingFace builds its index.



## 2027-01-02 — bot 可按要求換聲線

- `voice_say` 的 `voice` 參數可傳聲線 id 或名稱（例如「流螢」）；只影響這一句，下一句回到預設聲線。傳 `list` 會列出可用聲線。
- 指定了不存在或不明確的聲線（例如「女聲」對應多個）會回錯誤並附清單，不再悄悄退回預設聲線；角色卡已要求 bot 照實告訴群友。
- 實測合成速度（GPT-SoVITS，愛彌斯）：12 字約 1.9 秒、40 字約 3.2 秒、100 字約 6.9 秒。TTS 只能朗讀，不能唱歌。

### Voice switching

`voice_say(voice=...)` accepts a voice id or name for one utterance; unknown or ambiguous names return an error with the voice list instead of falling back silently. TTS reads text; it does not sing.



## 2027-01-02 14:00 — 回應變慢：等待被 @ 打斷、縮短睡前等待

- 原因（日誌實測）：群 100000001 設為「每句都喚醒」，AI 喚醒後不結束回合，反覆呼叫 `qq_wait_for_messages`（48 次、平均 226 秒、最長 600 秒、合計約 3 小時），回合掛了 31 分鐘才被租約解除；期間所有 @ 只能「會話繁忙，暫存喚醒」。發訊息、語音、戳一戳都是秒級，不是瓶頸。
- `preSleepWaitMs` 由 600 秒降為 60 秒，`recommendedHint` 改成「回完就結束回合」並說明每句話都會喚醒、@ 會自動叫醒。
- **@ 併入同一個話題**：AI 正在等待時若來了 @／私聊／提問／名字／拍一拍，bridge 會打斷那次等待（回傳 `interrupted: true` 與新訊息），讓 AI 在同一回合處理，不必等整個回合結束。只打斷「等待」，AI 正在思考或發訊息時不動它。可用 `socialV2.wake.interruptWaitOnMention: false` 關閉。
- 記住不支援 reasoningEffort 的 provider/model（Kiro），之後直接不帶，省掉每個新會話的兩次失敗重試。
- 測試：隔離測試（@ 打斷、非喚醒原因不打斷、無等待時無殘留、開關）、wait 租約回歸、failover、禁言測試全過。

### Responsiveness (2027-01-02)

The bridge interrupts an in-progress `qq_wait_for_messages` when an @ / private / question / name mention / poke arrives (`interrupted: true`), pre-sleep wait is 60 s, and models that reject reasoningEffort are remembered.



## 2027-01-02 15:00 — 找聲線：成品模型、多遊戲語音來源

- **成品模型**：網站「找角色聲線」新增「成品模型（GPT-SoVITS）」模式，搜 HuggingFace 上別人訓練好的 GPT-SoVITS 模型（.ckpt + .pth）。安裝前顯示授權、檔案大小、HuggingFace 安全掃描狀態；只有掃描完成且沒有問題、同時有 GPT 與 SoVITS 檔的才可安裝（.ckpt／.pth 是 pickle 格式，載入可能執行程式碼）。下載到 `voice-models/`（git-ignored），記錄來源倉庫、授權與 sha256。每個聲線可帶自己的模型，合成前由 `voice_client.ensure_weights` 透過 api_v2 的 `/set_gpt_weights`、`/set_sovits_weights` 切換，記住目前載入的組合避免重複切換；沒有自帶模型的聲線（例如愛彌斯）會自動換回預設權重。GPT-SoVITS 重啟時會清掉記錄。
- **搜不到 Cyrene／Hysilens 的原因**：別名表只有「中文→英文」，輸入英文名時不知道屬於哪個遊戲，也就不會去搜遊戲命名的資料集（例如 `simon3000/starrail-voice`，裡面其實有 Cyrene 263 句、Hysilens 40 句）。現在中英文都可查（約 180 個角色別名，涵蓋原神、崩鐵、絕區零、鳴潮、明日方舟），並內建各遊戲已確認可用的多角色語音集。HuggingFace 上沒有 Hysilens 的成品模型，只有語音資料集。
- **多遊戲來源**（皆經 HuggingFace datasets-server，免登入）：原神 `simon3000/genshin-voice`、崩鐵 `simon3000/starrail-voice`、絕區零 `simon3000/zenless-voice`、鳴潮 `Juicesyo/WutheringWaves-Encore-voice-zh/en`、明日方舟 `deepghs/arknights_voices_zh/jp/en`（用 char_id 比對）。按角色與語言篩選，並在本地再驗證語言。
- **沒做的網站**：Fandom、wuwa.wiki、prts.wiki 有 Cloudflare 或 403 擋掉；BWIKI（wiki.biligame.com）連續請求後回 567 限流，且各遊戲頁面結構不同，沒有穩定的抓法，所以沒接。幻塔、二重螺旋、異環、藍色星原、白銀之城、終末地、崩壞三在 HuggingFace 上沒找到可用的語音資料集。
- 修正：搜尋列出現的 `n 亂碼（PowerShell 跳脫字元寫進了 HTML）。

### Voice models and game sources (2027-01-02)

The voice finder can install ready-made GPT-SoVITS models from HuggingFace (security scan must be clean; license and sha256 recorded; stored in `voice-models/`, git-ignored) and each voice can carry its own weights. Character lookup works with Chinese or English names and covers Genshin, Honkai: Star Rail, Zenless Zone Zero, Wuthering Waves and Arknights via HuggingFace datasets. Fandom, wuwa.wiki and prts.wiki block scraping; BWIKI rate-limits (HTTP 567), so they are not used.

