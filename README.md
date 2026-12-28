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
