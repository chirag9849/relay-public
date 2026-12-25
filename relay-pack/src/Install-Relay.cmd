@echo off
rem Black background, bright white text: no words can vanish into the colour behind them.
color 0F
echo.
echo   Relay setup. Keep this window open until it says "Relay is installed."
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-Relay.ps1" %*
set "RC=%errorlevel%"
echo.
if not "%RC%"=="0" (
    echo   Relay setup did NOT finish. Read the lines above, fix what they say, then double-click Install-Relay.cmd again.
    echo   What is done is kept.
) else (
    echo   The setup has finished. Read the last line above to see if anything is left.
)
echo   Press any key to close this window.
pause >nul
exit /b %RC%
