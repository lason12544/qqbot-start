#requires -version 5.1
<#
  QQBot 停止（2026-12-24 版）
  ------------------------------------------------------------
  雙擊 Stop-QQBot.cmd：
    1. 叫控制台把 SnowLuma + qq-bridge 停掉（bridge 會先溫和存檔退出）。
    2. 關閉控制台伺服器自己。
  不會關 DSH Desktop。想關 DSH 請在控制台按 DSH 的「停止」。

  注意：PowerShell 5.1 第一次跑 Invoke-WebRequest 可能比較慢，所以判斷
  「控制台在不在」用 TCP 探測（Test-Port），不要用短 timeout 的 HTTP 探測。
#>
[CmdletBinding()]
param([switch]$Quiet)

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$port = 3199
try {
  $settingsFile = Join-Path $root 'settings.json'
  if (Test-Path -LiteralPath $settingsFile) {
    $settings = Get-Content -LiteralPath $settingsFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($settings.dashboardPort) { $port = [int]$settings.dashboardPort }
  }
} catch { }
$base = "http://localhost:$port"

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

function Stop-PortOwners([int]$p) {
  try {
    $conns = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction Stop
    foreach ($c in $conns) {
      & taskkill.exe /PID $c.OwningProcess /T /F 2>$null | Out-Null
    }
  } catch { }
}

$wasRunning = Test-Port $port

if ($wasRunning) {
  try {
    Invoke-RestMethod -Uri "$base/api/shutdown" -Method Post -ContentType 'application/json' -Body '{}' -TimeoutSec 15 | Out-Null
  } catch { }

  $deadline = (Get-Date).AddSeconds(30)
  while ((Get-Date) -lt $deadline) {
    if (-not (Test-Port $port)) { break }
    Start-Sleep -Milliseconds 400
  }
  if (Test-Port $port) {
    # 伺服器沒乖乖收尾：直接殺掉埠主（含其子程序）
    Stop-PortOwners $port
    Start-Sleep -Milliseconds 500
  }
}

# 保險：若控制台已不在、或有殘留的 QQ 服務／代理，仍把這些埠對應的程序收掉（不碰 DSH）
$leftPorts = @(3199, 3201, 3202, 3100, 3000, 3001, 5099)
$found = $false
foreach ($p in $leftPorts) {
  if (Test-Port $p) { $found = $true }
}
if ($found) {
  # bridge 先溫和停（若控制台不在，只能直接 taskkill）
  foreach ($p in @(3100, 3199, 3201, 3202, 5099, 3001, 3000)) { Stop-PortOwners $p }
  Start-Sleep -Milliseconds 800
  # SnowLuma 有父程序看門，會把子程序再拉起來：再清一次
  foreach ($p in @(3000, 3001, 5099)) { Stop-PortOwners $p }
}

if (-not $Quiet) {
  if ($wasRunning -or $found) { Write-Host 'QQBot 已停止（SnowLuma + qq-bridge + 控制台）。' }
  else { Write-Host 'QQBot 目前沒有在跑（找不到控制台或 QQ 服務）。' }
  Start-Sleep -Seconds 2
}
exit 0
