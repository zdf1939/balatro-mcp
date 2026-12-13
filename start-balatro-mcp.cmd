@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-local.ps1" -LaunchGame
set "TaskExitCode=%ERRORLEVEL%"
if not "%~1"=="--no-pause" pause
exit /b %TaskExitCode%
