' Kept for old callers only. Nothing in Relay starts through this file any more (10 Dec 2026): a Windows without VBScript cannot run it. See Get-RelayLaunch in relay-pack/src/Relay-Common.ps1.
' Opens the Relay window (app\RelayApp.ps1) without a black window behind it. This is what the Relay icon runs.
Option Explicit
Dim sh, fso, here
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = sh.ExpandEnvironmentStrings("%WINDIR%")   ' not this folder: an open window must not hold it
sh.Run "powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & here & "\app\RelayApp.ps1""", 0, False
