@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
".venv\Scripts\python.exe" scripts/train_intent_baseline.py
if errorlevel 1 echo Operation failed. Check the output above.
pause
