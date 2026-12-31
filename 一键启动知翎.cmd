@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
  goto ready
)
where py >nul 2>nul
if errorlevel 1 goto trypython
py -3.13 -c "import sys" >nul 2>nul && set "PY=py -3.13" && goto ready
py -3.12 -c "import sys" >nul 2>nul && set "PY=py -3.12" && goto ready
py -3.11 -c "import sys" >nul 2>nul && set "PY=py -3.11" && goto ready
py -3.14 -c "import sys" >nul 2>nul && set "PY=py -3.14" && goto ready
py -3 -c "import sys" >nul 2>nul && set "PY=py -3" && goto ready
:trypython
where python >nul 2>nul
if errorlevel 1 goto nopython
set "PY=python"
:ready
%PY% -m scripts.classroom_setup %*
if errorlevel 1 goto failed
exit /b 0
:nopython
echo Python 3.11-3.14 ^(64-bit^) was not found. Install Python and run this file again.
pause
exit /b 1
:failed
echo.
pause
exit /b 1
