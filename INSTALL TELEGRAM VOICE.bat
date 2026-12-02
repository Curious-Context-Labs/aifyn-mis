@echo off
cd /d "%~dp0app"
title MIS Tool - install voice notes (one time)
echo Installs offline voice recognition for Telegram voice notes (about 0.6 GB download, one time).
echo.
where py >nul 2>nul
if %errorlevel%==0 ( py install_voice.py ) else ( python install_voice.py )
pause
