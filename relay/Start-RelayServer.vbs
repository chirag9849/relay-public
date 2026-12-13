' Kept for old callers only. Nothing in Relay starts through this file any more (10 Dec 2026): a Windows without VBScript cannot run it. See Get-RelayLaunch in relay-pack/src/Relay-Common.ps1.
' Start the Relay web server (and the OpenAI-compatible endpoint Open WebUI uses) hidden.
' No terminal window and no browser. The server uses no graphics card; it starts the local AI
' only when a question needs it. A second copy refuses to start if port 8765 is taken.
Option Explicit
Dim sh, fso, here, pyw, cmd
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Python314\pythonw.exe"
If Not fso.FileExists(pyw) Then pyw = "pythonw.exe"
sh.CurrentDirectory = here
cmd = """" & pyw & """ """ & here & "\server.py"" --no-browser"
sh.Run cmd, 0, False
