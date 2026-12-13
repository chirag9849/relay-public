<#
.SYNOPSIS
  Adds or removes one part of Relay. The Relay window's Parts buttons run it (hidden); you can run it too.

.DESCRIPTION
      powershell -ExecutionPolicy Bypass -File .\Relay-Parts.ps1 -List
      powershell -ExecutionPolicy Bypass -File .\Relay-Parts.ps1 -Add desk
      powershell -ExecutionPolicy Bypass -File .\Relay-Parts.ps1 -Remove extras
  The parts: code (Claude Code), extras (helpers for Claude Code), desk (the desktop app chip), browser (the browser
  chip). The core (the server, the Relay window, the key, activation) always stays. The choice is saved in
  data\parts.json, so an update keeps it. Removing takes out only what Relay added for that part.
  Exit code: 0 done, 1 done in part (the lines say what is left), 2 not understood (nothing changed).
#>
[CmdletBinding()]
param(
    [string]$Target = '',
    [string]$ProfileDir = '',
    [string]$StartupDir = '',
    [string]$PythonExe = '',
    [string]$TaskName = '',
    [string]$DeskTaskName = '',
    [string]$WatchTaskName = '',
    [ValidateSet('', 'code', 'extras', 'desk', 'browser')][string]$Add = '',
    [ValidateSet('', 'code', 'extras', 'desk', 'browser')][string]$Remove = '',
    [switch]$List,
    [switch]$NoStart,              # adding the desk part: do not start the desk helper now
    [switch]$NoSave                # the uninstaller: change the part but do not write data\parts.json
)

$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot
if (-not $Target) { $Target = $(if (Test-Path -LiteralPath (Join-Path $Here 'server.py')) { $Here } else { Join-Path $env:LOCALAPPDATA 'Relay' }) }
if (-not $ProfileDir) { $ProfileDir = $env:USERPROFILE }
if (-not $StartupDir) { $StartupDir = [Environment]::GetFolderPath('Startup') }
$Target = [IO.Path]::GetFullPath($Target)
$ClaudeDir = Join-Path $ProfileDir '.claude'
$IsThrowaway = [IO.Path]::GetFullPath($ProfileDir).TrimEnd('\') -ne [IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\')
if (-not $TaskName -and -not $IsThrowaway) { $TaskName = 'Relay Server' }
if (-not $DeskTaskName -and -not $IsThrowaway) { $DeskTaskName = 'Relay Desk Helper' }
if (-not $WatchTaskName -and -not $IsThrowaway) { $WatchTaskName = 'Relay Game Watch' }
$FakeBin = $env:RELAY_TEST_FAKE_BIN
$MayInstall = (-not $IsThrowaway) -or [bool]$FakeBin

. (Join-Path $Here 'Relay-Common.ps1')

if (-not (Test-Path -LiteralPath (Join-Path $Target 'server.py'))) {
    Write-Host ('  Relay is not installed in ' + $Target + '. Nothing changed.') -ForegroundColor Red
    exit 2
}
$now = Get-RelayParts
if ($List -or (-not $Add -and -not $Remove)) {
    foreach ($p in $RelayParts) { Say ($(if ($now[$p.Id]) { 'Installed      ' } else { 'Not installed  ' }) + $p.Name + ': ' + $p.Plain) }
    exit 0
}
if ($Add -and $Remove) { Warn 'Give -Add or -Remove, not both. Nothing changed.'; exit 2 }

$id = $(if ($Add) { $Add } else { $Remove })
$action = $(if ($Add) { 'add' } else { 'remove' })
$part = @($RelayParts | Where-Object { $_.Id -eq $id })[0]
Write-Host ''
Write-Host ($(if ($Add) { 'Adding ' } else { 'Removing ' }) + $part.Name) -ForegroundColor Cyan

# The new choice counts from here on (the desk helper's sign-in task follows it).
$next = [ordered]@{}
foreach ($k in $now.Keys) { $next[$k] = [bool]$now[$k] }
$next[$id] = ($action -eq 'add')
$RelayPartsNow = $next

$py = Find-Python
$ok = $false
try { $ok = Invoke-RelayPart $action $id $py (-not $NoStart) }
catch { Warn ('Stopped: ' + $_.Exception.Message) }
if (-not $NoSave -and ($ok -or $action -eq 'add')) {
    # A part added only in part still counts as chosen, so Remove can take out what was added. A removal that was left
    # half way keeps the part listed as installed, so Remove can be pressed again.
    try { Write-RelayParts $next } catch { Warn ('Could not save the choice in ' + (Get-RelayPartsFile) + '.') }
}
if ($ok) {
    Write-Host ('  Done: ' + $part.Name + $(if ($Add) { ' is installed.' } else { ' is removed.' })) -ForegroundColor Green
    if ($id -in 'code', 'extras') { Say 'Claude Code chats that are already open notice it from your next message.' }
    exit 0
}
Write-Host ('  Not finished: see the lines above for what is left.') -ForegroundColor Yellow
exit 1
