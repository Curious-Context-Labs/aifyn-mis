@echo off
cd /d "%~dp0app"
title Management MIS - keep this window open
echo Starting Management MIS...
echo (Your browser will open automatically. Keep this window open while you use it.)
echo.
where py >nul 2>nul
if %errorlevel%==0 ( py mis.py ) else ( python mis.py )
pause
