@echo off
REM One-click setup for the Microsoft Foundry + Azure Blob changes. Double-click, or run setup-rag.cmd in a terminal.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup-rag.ps1" %*
echo.
pause
