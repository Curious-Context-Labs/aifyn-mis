@echo off
rem MIS Tool by AiFyn - demo on synthetic books (no Tally, no client data). Stop with Ctrl+C.
cd /d "%~dp0"
py tools\demo.py %*
if errorlevel 1 pause
