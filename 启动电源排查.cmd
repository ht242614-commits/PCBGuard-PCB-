@echo off
setlocal
cd /d "%~dp0"
python -X utf8 power_demo.py --serve
if errorlevel 1 pause
