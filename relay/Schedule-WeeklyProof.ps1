<#
Schedules relay\proof_weekly.py (the weekly proof) to run once a week, with no window, as the signed-in user (no admin
rights). Written 4 Dec 2026 on Linux and NEVER RUN by the session that wrote it (no Windows scheduler there). Modelled on
Schedule-NightlyImprove.ps1. Owner: run it once by hand.

  powershell -ExecutionPolicy Bypass -File Schedule-WeeklyProof.ps1             # create or replace the task
  powershell -ExecutionPolicy Bypass -File Schedule-WeeklyProof.ps1 -ShowOnly   # print what it would do, change nothing
  powershell -ExecutionPolicy Bypass -File Schedule-WeeklyProof.ps1 -Remove     # delete the task

What the task does: pythonw.exe proof_weekly.py every Thursday at 04:10 (change with -Day and -Time 'HH:mm'), after the
nightly retrain at 03:30, hidden, run if missed. One run at a time, stopped after 30 minutes. It scores last week's
sealed messages once (the router frozen a week earlier against the router as it is now, with always-Sonnet and a
same-cost mix beside them), then freezes the router for next week. It writes relay\data\proof_ledger.jsonl,
relay\data\proof_frozen\ and relay\data\proof_week.json (numbers only) and makes no API call.
Off: config "proof": {"enabled": false} (the task then exits at once). Not part of the friend pack (owner only).

It needs a Python 3.14 with numpy (it loads nightly_improve.py). Same search as the nightly script.
#>
param([string]$Pythonw = '',
      [string]$Time = '04:10',
      [ValidateSet('Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday')][string]$Day = 'Thursday',
      [switch]$Remove,
      [switch]$ShowOnly)

$ErrorActionPreference = 'Stop'
$TaskName = 'Relay Weekly Proof'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here 'proof_weekly.py'

if ($Remove) {
    if ($ShowOnly) { Write-Host "Would remove the scheduled task '$TaskName'."; exit 0 }
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Removed '$TaskName'."
    } else { Write-Host "No task named '$TaskName'." }
    exit 0
}

if (-not (Test-Path -LiteralPath $script)) { Write-Host "Not found: $script"; exit 1 }
if ($Time -notmatch '^([01]?\d|2[0-3]):[0-5]\d$') { Write-Host "-Time must look like 03:30 (24 hour clock)."; exit 1 }

$pw = $Pythonw
if (-not $pw) {
    $found = Get-Command pythonw.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { $pw = $found.Source }
}
if (-not $pw) {
    $try = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\pythonw.exe'
    if (Test-Path -LiteralPath $try) { $pw = $try }
}
if (-not $pw -or -not (Test-Path -LiteralPath $pw)) { Write-Host "No pythonw.exe found. Pass it with -Pythonw 'C:\...\pythonw.exe'."; exit 1 }

# The same Python must have numpy (nightly_improve.py, which this loads, needs it), or each run would only fail.
$py = Join-Path (Split-Path -Parent $pw) 'python.exe'
if (-not (Test-Path -LiteralPath $py)) { Write-Host "No python.exe beside $pw, so numpy cannot be checked."; exit 1 }
$probe = Start-Process -FilePath $py -ArgumentList '-c "import numpy"' -Wait -PassThru -WindowStyle Hidden
if ($probe.ExitCode -ne 0) { Write-Host "That Python has no numpy ($py). Use one that has it, with -Pythonw."; exit 1 }

Write-Host "Task:    $TaskName, every $Day at $Time, hidden, runs if missed"
Write-Host "Program: $pw"
Write-Host "Script:  $script"
if ($ShowOnly) { Write-Host 'ShowOnly: nothing was changed.'; exit 0 }

$action = New-ScheduledTaskAction -Execute $pw -Argument ('"' + $script + '"') -WorkingDirectory $here
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Day -At $Time
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -Hidden
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description 'Relay: weekly proof on sealed messages, scored once (relay\proof_weekly.py)' -Force | Out-Null
Write-Host "Scheduled. Check it in Task Scheduler. The first run only freezes the router; the first result comes a week later."
