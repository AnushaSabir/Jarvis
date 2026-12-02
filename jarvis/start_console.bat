@echo off
cd /d "%~dp0"
python ultimate_jarvis.py --console
if errorlevel 1 pause
