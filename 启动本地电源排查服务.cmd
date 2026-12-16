@echo off
setlocal
cd /d "%~dp0"
echo Requires Python 3.9 or later. Keep this window open while using the service.
echo After startup, open http://127.0.0.1:8765/ in your browser.
python -X utf8 power_demo.py --serve
if errorlevel 1 pause
