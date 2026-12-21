@echo off
setlocal
cd /d "%~dp0.."
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -u -m scripts.community_local
) else (
  set "PYTHONPATH=%CD%;%CD%\..\..\.venv\Lib\site-packages;%CD%\..\..\.pytest_tmp\06v-winrt"
  "..\..\.venv\Scripts\python.exe" -S -u -m scripts.community_local
)
if errorlevel 1 pause
