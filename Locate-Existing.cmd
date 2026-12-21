@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python is required. See START-HERE.txt.
  pause
  exit /b 1
)
python -I "%~dp0Launch.py" --locate
pause
