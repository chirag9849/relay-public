"""Starts the desk helper with no console at all: pythonw.exe start.py <DeskHelper.ps1> -NoAuto

A sign-in task that runs powershell.exe itself gets a console before -WindowStyle Hidden is read. Windows Terminal shows it
and can only minimise it, so "Windows PowerShell" stayed in the taskbar as long as the helper ran (2 Jan 2027).
"""
import os
import subprocess
import sys

subprocess.Popen([os.path.join(os.environ.get("WINDIR", r"C:\Windows"), r"System32\WindowsPowerShell\v1.0\powershell.exe"),
                  "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", *sys.argv[1:]],
                 creationflags=subprocess.CREATE_NO_WINDOW)
