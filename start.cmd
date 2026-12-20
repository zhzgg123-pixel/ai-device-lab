@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "OP=%~1"
if "%OP%"=="" set "OP=open"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" tools\bootstrap.py "%OP%"
) else (
  where py.exe >nul 2>&1
  if errorlevel 1 (
    python.exe tools\bootstrap.py "%OP%"
  ) else (
    py.exe -3.12 tools\bootstrap.py "%OP%"
  )
)
if errorlevel 1 (
  echo AI Device Lab could not complete this operation. See README.md
  if not defined LAB_NONINTERACTIVE pause
  exit /b 1
)
exit /b 0
