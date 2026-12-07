@echo off
rem Starts Coach with no console window left open. For startup errors use Start Coach Diagnostic.cmd.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Coach's Python environment is missing. Use Start Coach Diagnostic.cmd.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "src\main.py"
