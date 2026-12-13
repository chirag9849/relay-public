' Kept for old callers only. Nothing in Relay starts through this file any more (10 Dec 2026): a Windows without VBScript cannot run it. See Get-RelayLaunch in relay-pack/src/Relay-Common.ps1.
' Starts the Relay desktop-app helper hidden (no window). It idles unless the Claude desktop app is in front on its Chat tab.
' In Startup since 28 Nov 2026. -NoAuto: it only suggests; nothing switches without a click.
' Remove -NoAuto to allow the automatic switch on brand-new chats. See relay\deskhelper\README.md.
Set sh = CreateObject("WScript.Shell")
here = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
sh.Run "powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & here & "\deskhelper\DeskHelper.ps1"" -NoAuto", 0, False
