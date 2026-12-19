@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\phase00\start.ps1" -OpenBrowser
exit /b %ERRORLEVEL%
