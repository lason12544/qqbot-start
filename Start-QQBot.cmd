@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem QQBot launcher (2026-12-24): hidden PowerShell -> server.mjs (port 3199).
rem This window closes right away. Use Start-QQBot-WithDSH.cmd to also launch DSH Desktop.
start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0Start-QQBot.ps1" %*
exit /b 0
