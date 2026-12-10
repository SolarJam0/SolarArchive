@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment missing. See README-v1.0.txt.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m PyInstaller --version
if errorlevel 1 (
  echo Install the build dependency first: .venv\Scripts\python.exe -m pip install pyinstaller
  pause
  exit /b 1
)
".venv\Scripts\python.exe" build_release.py %*
if errorlevel 1 (
  echo Build failed. Copy the error above.
  pause
  exit /b 1
)
pause
