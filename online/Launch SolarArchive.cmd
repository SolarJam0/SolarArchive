@echo off
setlocal
cd /d "%~dp0"
if exist "runtime\ready.txt" if exist "runtime\pythonw.exe" goto launch
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Setup Runtime.ps1"
if errorlevel 1 (
  echo Setup did not finish. Review the message above, then try again.
  pause
  exit /b 1
)
:launch
start "SolarArchive" "%~dp0runtime\pythonw.exe" "%~dp0main.py"
