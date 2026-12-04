@echo off
rem Double-click to start Relay. Extra options are passed on, for example: Start-Relay.bat -Port 8766
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-Relay.ps1" %*
if errorlevel 1 (
  echo.
  echo Relay stopped with an error. Read the message above.
  pause
)
endlocal
