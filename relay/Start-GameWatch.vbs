' Starts the Relay game watcher hidden (no window). Run at Windows sign-in from the Startup folder.
Set sh = CreateObject("WScript.Shell")
here = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
sh.Run "pythonw.exe """ & here & "\gamewatch.py""", 0, False
