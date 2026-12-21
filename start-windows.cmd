@echo off
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
python raspberry\start_local.py %*
if errorlevel 1 pause
