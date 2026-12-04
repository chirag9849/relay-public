@echo off
title Stop local AI
rem Frees the graphics card: unloads the local models and stops Ollama.
rem Run this before gaming. The local AI starts again by itself the next time you ask
rem Relay for something local or private (or open Start-Relay / Open WebUI).
python "%~dp0relay.py" stop
echo.
timeout /t 6
