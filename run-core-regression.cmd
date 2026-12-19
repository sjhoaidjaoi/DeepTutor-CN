@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\cn-regression\run.ps1" -Mode CORE
exit /b %ERRORLEVEL%
