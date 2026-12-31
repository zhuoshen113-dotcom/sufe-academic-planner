@echo off
setlocal
pushd "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
  python -X utf8 scripts\workflow.py search --interactive
) else (
  py -3 -X utf8 scripts\workflow.py search --interactive
)
if errorlevel 1 (
  echo Python 3.10+ is required. See README.md for setup.
  pause
)
popd
