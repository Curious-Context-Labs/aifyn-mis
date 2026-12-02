@echo off
cd /d "%~dp0"
title Management MIS - full re-sync from Tally
echo Pulls ALL months from Tally again (read-only). Use only if figures look wrong
echo or after big changes in Tally (e.g. a group was restructured). Normal use: Run-MIS-Dashboard.bat
echo.
where py >nul 2>nul
if %errorlevel%==0 ( py mis.py --full-resync ) else ( python mis.py --full-resync )
pause
