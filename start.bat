@echo off
title MySelfCare
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment .venv not found. See README.md
  pause
  exit /b 1
)
start "" /min cmd /c "timeout /t 6 /nobreak >nul & start http://127.0.0.1:8000/"
".venv\Scripts\python.exe" run.py
pause
