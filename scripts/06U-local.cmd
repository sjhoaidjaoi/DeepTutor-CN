@echo off
setlocal
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "DEEPTUTOR_MODEL_RUNTIME_MODE=offline_test"
set "CAMPUS_MODEL_STOP=1"
set "NEXT_TELEMETRY_DISABLED=1"
set "DEEPTUTOR_NEXT_DIST_DIR=.next-cn06u-build"
if not exist "web\.next-cn06u-build\standalone\server.js" (
  pushd web
  call npm run build
  if errorlevel 1 goto failed
  popd
)
".venv\Scripts\python.exe" -m scripts.cn_study_learning --chat
if errorlevel 1 goto failed
exit /b 0
:failed
echo Local preview did not start. See docs/TEAM-START.md
pause
exit /b 1
