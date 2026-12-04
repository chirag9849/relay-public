<#
Schedules relay\nightly_improve.py to run once a day, with no window, as the signed-in user (no admin rights).
Written 28 Nov 2026 and NEVER RUN by the session that wrote it (no Windows scheduler there). Owner: run it once by hand.

  powershell -ExecutionPolicy Bypass -File Schedule-NightlyImprove.ps1             # create or replace the task
  powershell -ExecutionPolicy Bypass -File Schedule-NightlyImprove.ps1 -ShowOnly   # print what it would do, change nothing
  powershell -ExecutionPolicy Bypass -File Schedule-NightlyImprove.ps1 -Remove     # delete the task

What the task does: pythonw.exe nightly_improve.py at 03:30 every day (change with -Time 'HH:mm'), hidden. If the PC was
off or asleep then, it runs as soon as it can after (StartWhenAvailable: "run if missed"). One run at a time, stopped
after one hour. It retrains router v5 on the judged messages and adopts the new weights only if they are no worse
(see the top of nightly_improve.py). It writes one line a day to relay\data\improve_log.jsonl (counts only) and makes no
API call. A running Relay server keeps the old weights until it is restarted; the hooks read new ones at their next run.

It needs a Python 3.14 with numpy. The script looks for pythonw.exe in -Pythonw, then on PATH, then in
%LOCALAPPDATA%\Programs\Python\Python314, and refuses to schedule unless that Python can "import numpy".
Not part of the friend pack (nightly_improve.py is owner only).
#>
param([string]$Pythonw = '',
      [string]$Time = '03:30',
      [switch]$Remove,
      [switch]$ShowOnly)

$ErrorActionPreference = 'Stop'
$TaskName = 'Relay Nightly Improve'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here 'nightly_improve.py'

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

# The same Python must have numpy (the trainer needs it), or the nightly run would only log an error every day.
$py = Join-Path (Split-Path -Parent $pw) 'python.exe'
if (-not (Test-Path -LiteralPath $py)) { Write-Host "No python.exe beside $pw, so numpy cannot be checked."; exit 1 }
$probe = Start-Process -FilePath $py -ArgumentList '-c "import numpy"' -Wait -PassThru -WindowStyle Hidden
if ($probe.ExitCode -ne 0) { Write-Host "That Python has no numpy ($py). Use one that has it, with -Pythonw."; exit 1 }

Write-Host "Task:    $TaskName, every day at $Time, hidden, runs if missed"
Write-Host "Program: $pw"
Write-Host "Script:  $script"
if ($ShowOnly) { Write-Host 'ShowOnly: nothing was changed.'; exit 0 }

$action = New-ScheduledTaskAction -Execute $pw -Argument ('"' + $script + '"') -WorkingDirectory $here
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1) -Hidden
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description 'Relay: retrain router v5 on judged messages, adopt only if no worse (relay\nightly_improve.py)' -Force | Out-Null
Write-Host "Scheduled. Check it in Task Scheduler, or look at relay\data\improve_log.jsonl tomorrow."
