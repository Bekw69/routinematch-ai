@echo off
title MySelfCare
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment .venv not found. See README.md
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -c "import zxingcpp, PIL" 2>nul
if errorlevel 1 (
  echo Installing new packages, this happens once...
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
  if errorlevel 1 echo Packages were not installed. Barcode scanning will be off, the rest works.
)
start "" /min cmd /c "timeout /t 6 /nobreak >nul & start http://127.0.0.1:8000/"
".venv\Scripts\python.exe" run.py
pause
