@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv-release\Scripts\python.exe" (
  echo Virtual environment missing. See docs/rc3-build.md.
  pause
  exit /b 1
)
".venv-release\Scripts\python.exe" -m PyInstaller --version
if errorlevel 1 (
  echo Install the build dependency first: .venv-release\Scripts\python.exe -m pip install -r requirements-release.txt
  pause
  exit /b 1
)
".venv-release\Scripts\python.exe" build_release.py %*
if errorlevel 1 (
  echo Build failed. Copy the error above.
  pause
  exit /b 1
)
pause
