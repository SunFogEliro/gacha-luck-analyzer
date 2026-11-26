@echo off
cd /d "%~dp0"
if exist "%~dp0.venv312\Scripts\python.exe" (
  "%~dp0.venv312\Scripts\python.exe" "%~dp0launch.py" gui
) else (
  python "%~dp0launch.py" gui
)
