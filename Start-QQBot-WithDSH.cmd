@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem QQBot launcher + DSH Desktop (2026-12-24).
start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0Start-QQBot.ps1" -StartDsh %*
exit /b 0
