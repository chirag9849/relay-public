@echo off
rem Shows what works in Relay and offers to finish what is left. No admin rights.
setlocal
color 0F
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Check-Relay.ps1" %*
set "RC=%errorlevel%"
echo.
if not "%RC%"=="0" echo   Relay is not fully set up yet. Read the lines marked NOT YET above.
echo   Press any key to close this window.
pause >nul
exit /b %RC%
