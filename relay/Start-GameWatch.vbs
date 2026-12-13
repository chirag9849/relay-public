' Kept for old callers only. Nothing in Relay starts through this file any more (10 Dec 2026): a Windows without VBScript cannot run it. See Get-RelayLaunch in relay-pack/src/Relay-Common.ps1.
' Starts the Relay game watcher hidden (no window). Run at Windows sign-in from the Startup folder.
Set sh = CreateObject("WScript.Shell")
here = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
sh.Run "pythonw.exe """ & here & "\gamewatch.py""", 0, False
