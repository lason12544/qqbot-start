# QQbotStart — 本機 QQ Bot 控制台

一個 Windows 本機小工具：用一頁式控制台管理 **SnowLuma（OneBot v11）→ qq-bridge → DeepSeek Harness（DSH）** 的啟動、健康檢查、日誌與模型設定；另外附有以圖搜圖／Pixiv 發圖，以及米遊資料站查詢的 MCP 工具。

> 本 repo **只包含筆者自己嘅控制台同工具程式碼**。SnowLuma、qq-bridge、DeepSeek Harness 都係第三方軟件，**唔包含喺呢個 repo**，要自己另外安裝同配置。

## 內容

```text
server.mjs                 控制台／服務監控／本機 reverse proxy／設定 API
public/index.html          控制台網頁
image-tools/               以圖搜圖（SauceNAO + trace.moe + 可選 Google Vision）／Pixiv 發圖
mai-web-mcp/               公開網頁、米遊圖鑑與資料站查詢 MCP（含 local_mai-web MIT plugin）
Start-QQBot*.cmd / .ps1    本機啟動腳本
Stop-QQBot*.cmd / .ps1     停止腳本
settings.example.json      設定範本（複製成 settings.json 再改）
requirements.txt           Python 套件
```

## 需要先安裝嘅第三方元件

- **SnowLuma**：請自行到官方項目安裝同登入，開啟 OneBot **HTTP API**（預設 3000）同 **WebSocket 服務端**（預設 3001）。<https://github.com/SnowLuma/SnowLuma>
- **qq-bridge**：請自行 clone／安裝上游項目：<https://github.com/Derpyu520/qq-bridge>（PolyForm Noncommercial License 1.0.0；本 repo 冇包含佢嘅源碼）。
- **DeepSeek Harness（DSH）Desktop**：請自行安裝；本工具會用你設定嘅路徑啟動佢。
- **Node.js**：建議 Node.js 22+（SnowLuma 可能要求更新版本，以佢官方要求為準）。
- **Python**：建議 3.11+（本機環境用 3.13）；喺 `mai-web-mcp\` 建立 `.venv` 並安裝套件：
  ```powershell
  python -m venv mai-web-mcp\.venv
  mai-web-mcp\.venv\Scripts\python.exe -m pip install -r requirements.txt
  ```

## 設定

1. 複製 `settings.example.json` 做 `settings.json`，改入面嘅路徑同查詢目標：
   - `snowlumaDir`：SnowLuma 安裝目錄
   - `bridgeDir`：qq-bridge 目錄
   - `dshExe`：DeepSeek Harness 執行檔路徑
   - `dshProfileDir`：DSH profile 目錄（預設用目前 Windows 使用者家目錄下嘅 `.dsh\profiles\desktop`）
   - `expectedBotQQ`：預期登入嘅 bot QQ 號
   - `watchGroup`（可選）：想喺「測試 Bot」狀態顯示邊個群嘅喚醒狀態；留空就取 `qq-bridge\config.json` 嘅第一個 allowed group
2. 按 qq-bridge 上游文件建立 `qq-bridge\config.json`（可以用上游 `config.example.json` 做範本），至少設定：
   - `snowluma.httpUrl` / `snowluma.wsUrl` / `snowluma.accessToken`
   - `ownerQQ`、`allow.groups`、`allow.private`
   - `dsh` 連線、`socialV2.agentPreset` 等
3. 圖片／Pixiv 功能：
   - 控制台「圖片 / Pixiv」可以設定按群／按人嘅 R17、R18 白名單，以及 R18 合併轉發。
   - SauceNAO／Google Vision API key、Pixiv refresh token 只存喺 `qq-bridge\state\media-secrets.json`（本 repo 唔會有）。
   - Pixiv 登入可以喺控制台用「一鍵瀏覽器登入」或手動 PKCE；詳見 [image-tools/README.md](image-tools/README.md)。
4. DSH 嘅 MCP 設定：喺你嘅 DSH profile（`cordis.patch.yml`）加入 `mcp-mai-web`（stdio，用上面 `.venv\Scripts\python.exe` 執行 `mai-web-mcp\server.py`）；詳細工具同設定見 [mai-web-mcp/README.md](mai-web-mcp/README.md)。`image-tools` 嘅 `image_search`／`pixiv_send` 會經 `mai-web-mcp/server.py` 註冊到 `mcp__mai-web__` namespace。

## 啟動

雙擊 `Start-QQBot.cmd`（或 `Start-QQBot-WithDSH.cmd` 順便開 DSH），跟住打開 <http://localhost:3199/>。

控制台主要 API：

- `GET /api/status`：服務狀態
- `POST /api/action` `{ "action": "start|stop|restart", "target": "all|qq|snowluma|bridge|dsh" }`
- `GET /api/media/config`、`POST /api/media/policy`、`POST /api/media/secrets`、`POST /api/media/image-search`
- `GET /api/model`、`POST /api/model`
- Pixiv 登入：`POST /api/pixiv/login/start|browser|complete`、`POST /api/pixiv/verify`

## 以圖搜圖／Pixiv 發圖重點

- `image_search`：SauceNAO 結果會按相似度排序，最高分候選（連相似度百分比）**唔論高低都會列出**；Pixiv 結果附作品連結。另有 trace.moe（動畫截圖），有設定 key 就加 Google Vision。
- `pixiv_send`：按群／按人白名單檢查 R17 或 R18；`rating="auto"` 會選該對象已開放嘅最高級別。
  - 每幅作品會經 `illust_detail` 攞齊所有分頁（每幅最多 12 頁），唔會再只發封面。
  - 每幅作品只計一個 `count`（1–2 幅）；總圖片超過 4 張會自動分批發。
  - 發送時會喺 QQ 訊息／合併轉發連埋作品標題、作者同 `https://www.pixiv.net/artworks/...` 連結。
- 詳細設定、限制同 API 見 [image-tools/README.md](image-tools/README.md)。

## 私隱／安全

- `settings.json`、`config.json`、`state/`、`logs/`、`backups/`、`media-secrets.json` 同所有 token／cookie 都已經列喺 `.gitignore`。**唔好為咗方便用 `git add -f` 加返佢哋。**
- 如果你之前 commit 過密鑰，之後刪 commit 都唔夠：要立即更換相關 token／key（SnowLuma access token、qq-bridge console token、會話 agent token、SauceNAO／Google Vision key、Pixiv refresh token）。
- 控制台預設只綁 `127.0.0.1`，唔好直接 expose 去公網。

## 第三方聲明

- `qq-bridge`：Copyright 2026 Derpyu520 and qq-bridge / QSH contributors，PolyForm Noncommercial License 1.0.0（本 repo 未包含其源碼）。
- SnowLuma：由 SnowLumaDevs 提供，受其 EULA／授權條款約束（本 repo 未包含其軟件或二進位檔）。
- `mai-web-mcp/original`：local_mai-web plugin，manifest 標示 MIT；`more_sites.py` 等擴充亦保留原本出處說明。
- 本 repo 內原創程式碼授權：作者自行決定（如要公開可加 `LICENSE`）。
