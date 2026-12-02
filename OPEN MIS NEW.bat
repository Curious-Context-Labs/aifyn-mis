@echo off
cd /d "%~dp0app"
title Management MIS (new design) - keep this window open
echo Starting Management MIS - new design...
echo (Your browser will open the new design. Keep this window open while you use it.)
echo (If the MIS is already running, this just opens the new design in the browser.)
echo.
where py >nul 2>nul
if %errorlevel%==0 ( py mis.py --new ) else ( python mis.py --new )
pause
