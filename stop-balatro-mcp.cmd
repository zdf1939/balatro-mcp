@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\stop-local.ps1"
if not "%~1"=="--no-pause" pause
