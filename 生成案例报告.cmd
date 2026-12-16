@echo off
setlocal
cd /d "%~dp0"
echo Generates case reports. Requires Python 3.9 or later.
echo This script does not start the interactive web service.
python -X utf8 demo.py
if errorlevel 1 (
  pause
  exit /b 1
)
pause
