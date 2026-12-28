#requires -version 5.1
<#
  QQBot 一鍵啟動（2026-12-24 版）
  ------------------------------------------------------------
  雙擊 Start-QQBot.cmd（或 Start-QQBot-WithDSH.cmd）。

  這個腳本很小，真正的工作都在 server.mjs：
    - 第一次啟動時把控制台伺服器以「隱藏視窗」方式常駐在背景（port 3199）。
    - 伺服器自己會把沒在跑的 SnowLuma / qq-bridge 拉起來，並且在它們掛掉時自動重啟。
    - 然後用預設瀏覽器打開 http://localhost:3199/。

  參數：
    -StartDsh   順便叫 DSH Desktop 起來（沒開的話）
    -NoBrowser  不要自動開瀏覽器
    -NoStart    只啟動控制台伺服器（不要自動拉 QQ 服務；給除錯用）
#>
[CmdletBinding()]
param(
  [switch]$StartDsh,
  [switch]$NoBrowser,
  [switch]$NoStart
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$settingsFile = Join-Path $root 'settings.json'
$port = 3199
try {
  if (Test-Path -LiteralPath $settingsFile) {
    $settings = Get-Content -LiteralPath $settingsFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($settings.dashboardPort) { $port = [int]$settings.dashboardPort }
  }
} catch { }

$base = "http://localhost:$port"
$server = Join-Path $root 'server.mjs'
$logDir = Join-Path $root 'logs'
$errLog = Join-Path $logDir 'server-error.log'

function Show-Alert([string]$message) {
  try {
    Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
    [System.Windows.Forms.MessageBox]::Show($message, 'QQBot 控制台', 'OK', 'Warning') | Out-Null
  } catch {
    Write-Host $message -ForegroundColor Red
  }
}

# 用 TCP 探測（很快、不靠 Invoke-WebRequest）。PowerShell 5.1 第一次跑
# Invoke-WebRequest 可能先卡 1~2 秒初始化，2 秒 timeout 會誤判「沒在跑」而重複開。
function Test-Port([int]$p, [int]$timeoutMs = 600) {
  $client = New-Object System.Net.Sockets.TcpClient
  try {
    $iar = $client.BeginConnect('127.0.0.1', $p, $null, $null)
    if (-not $iar.AsyncWaitHandle.WaitOne($timeoutMs)) { return $false }
    $client.EndConnect($iar)
    return $true
  } catch {
    return $false
  } finally {
    $client.Close()
  }
}

function Test-Dashboard {
  if (-not (Test-Port $port)) { return $false }
  try {
    $r = Invoke-WebRequest -Uri "$base/api/ping" -UseBasicParsing -TimeoutSec 10 -ErrorAction Stop
    return ($r.StatusCode -eq 200 -and $r.Content -match 'qqbot-start')
  } catch {
    return $false
  }
}

$alreadyUp = Test-Port $port

if (-not $alreadyUp) {
  $node = 'C:\Program Files\nodejs\node.exe'
  if (-not (Test-Path -LiteralPath $node)) {
    $cmd = Get-Command node.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd) { $node = $cmd.Source } else { $node = $null }
  }
  if (-not $node) {
    Show-Alert "找不到 Node.js（預期在 C:\Program Files\nodejs\node.exe）。請先安裝 Node.js 再試。"
    exit 1
  }
  if (-not (Test-Path -LiteralPath $server)) {
    Show-Alert "找不到控制台伺服器：$server"
    exit 1
  }

  if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
  try {
    Start-Process -FilePath $node -ArgumentList @("`"$server`"") -WorkingDirectory $root -WindowStyle Hidden -ErrorAction Stop | Out-Null
  } catch {
    Show-Alert "無法啟動控制台伺服器：$($_.Exception.Message)"
    exit 1
  }

  $deadline = (Get-Date).AddSeconds(30)
  while ((Get-Date) -lt $deadline) {
    if (Test-Port $port) { break }
    Start-Sleep -Milliseconds 300
  }

  if (-not (Test-Port $port)) {
    $detail = ''
    if (Test-Path -LiteralPath $errLog) {
      $detail = (Get-Content -LiteralPath $errLog -Encoding UTF8 -Tail 4) -join "`n"
    }
    if (-not $detail) {
      $dashboardLog = Join-Path $logDir 'dashboard.log'
      if (Test-Path -LiteralPath $dashboardLog) {
        $detail = (Get-Content -LiteralPath $dashboardLog -Encoding UTF8 -Tail 8) -join "`n"
      }
    }
    Show-Alert ("控制台起不來（$base）。`n可能原因：port $port 被其他程式占用、Node.js 版本太舊，或 server.mjs 有錯。`n`n$detail`n`n完整日誌：$logDir\dashboard.log")
    exit 1
  }
}

# 確認 3199 上真的是我們的服務（避免剛好被別的程式占用而誤開）
if (-not (Test-Dashboard)) {
  Show-Alert "port $port 有程式在聽，但不是 QQBot 控制台（/api/ping 沒有回應 qqbot-start）。`n請檢查是否有其他程式占用 port $port，或先關掉它再試。"
  exit 1
}

if ($NoStart) {
  # 只開控制台伺服器：把剛自動啟動的服務停掉（桌面上可能已經被 autoStart 拉起來）
  try { Invoke-RestMethod -Uri "$base/api/action" -Method Post -ContentType 'application/json' -Body '{"action":"stop","target":"all"}' -TimeoutSec 20 | Out-Null } catch { }
}

if ($StartDsh) {
  try {
    Invoke-RestMethod -Uri "$base/api/action" -Method Post -ContentType 'application/json' -Body '{"action":"start","target":"dsh"}' -TimeoutSec 20 | Out-Null
  } catch { }
}

if (-not $NoBrowser) {
  try { Start-Process $base } catch { }
}

exit 0
