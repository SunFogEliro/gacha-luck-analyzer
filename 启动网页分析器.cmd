@echo off
cd /d "%~dp0"
if exist "%~dp0.venv312\Scripts\python.exe" (
  "%~dp0.venv312\Scripts\python.exe" -m webapp.launch %*
) else (
  python -m webapp.launch %*
)
if errorlevel 1 pause
