@echo off
cd /d "%~dp0app"
title MIS Tool - Telegram bot token
where py >nul 2>nul
if %errorlevel%==0 ( py set_telegram_token.py ) else ( python set_telegram_token.py )
pause
