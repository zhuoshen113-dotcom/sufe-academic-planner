@echo off
setlocal
pushd "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
  python -X utf8 scripts\workflow.py doctor --online
) else (
  py -3 -X utf8 scripts\workflow.py doctor --online
)
popd
pause
