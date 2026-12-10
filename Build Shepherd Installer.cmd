@echo off
rem Rebuilds from Shepherd-Content: dist-shepherd\Shepherd-Setup-1.0.1.exe and the Shepherd zip.
rem Waits safely if Zero Hour is running; takes about 3-5 minutes.
cd /d "%~dp0"
".venv\Scripts\python.exe" tools\build_export.py --with-notes --installer
if errorlevel 1 (
  echo.
  echo Build did not finish. If it says "Deferred", close Zero Hour and try again.
) else (
  echo.
  echo Done. Your installer is in the dist-shepherd folder.
)
pause
