@echo off
rem Start the CloudPool dashboard. Close this window to stop it.
cd /d "%~dp0"
python cloudpool_dashboard.py
if errorlevel 1 pause
