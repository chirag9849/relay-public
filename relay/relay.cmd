@echo off
rem Relay terminal command. Examples:
rem   relay ask "summarise this paragraph: ..."
rem   relay ask --tier local "explain recursion simply"
rem   relay status
rem   relay doctor
rem   relay chat      (opens the web chat)
if /I "%~1"=="chat" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-Relay.ps1"
  goto :eof
)
python "%~dp0relay.py" %*
