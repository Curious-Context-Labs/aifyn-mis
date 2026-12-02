@echo off
cd /d "%~dp0"
title Management MIS - Companies (keep this window open)
echo Opening the Companies page of the MIS (fetch each Tally company one by one)...
echo (Your browser will open automatically. Keep this window open while you use it.)
echo.
where py >nul 2>nul
if %errorlevel%==0 ( py mis.py --companies ) else ( python mis.py --companies )
pause
