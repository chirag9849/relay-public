<#
.SYNOPSIS
  Shows what works and what does not in this Relay (OK, NOT YET, NOT TESTED), and offers to finish what is left.

.DESCRIPTION
  Start menu, "Check Relay". It is the same list the installer ends with. No admin rights. Nothing is changed unless
  you say yes to a question. -NoFix only shows the list. The Relay window uses two more: -Json writes the list to a
  file and changes nothing, and -Only does one step (-Only plan: Claude Code and your Claude plan).
#>
[CmdletBinding()]
param(
    [string]$Target = '',
    [string]$ProfileDir = '',
    [string]$StartupDir = '',
    [string]$PythonExe = '',
    [switch]$NoFix,
    [string]$TaskName = '',        # the sign-in tasks (default: "Relay Server", "Relay Desk Helper", "Relay Game Watch"; none in a throwaway run)
    [string]$DeskTaskName = '',
    [string]$WatchTaskName = '',
    [string]$Json = '',
    [switch]$TestKey,               # unused: a Relay window from before 7.0, open across an update, still passes it
    [ValidateSet('', 'plan', 'activation', 'extension', 'profile', 'freekey')][string]$Only = '',
    [ValidateSet('', 'groq')][string]$Provider = ''   # with -Only freekey: the key for this free-model provider (the Relay window passes it in RELAY_FREE_KEY_IN, never on a command line)
)

$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot
if (-not $Target) { $Target = $(if (Test-Path -LiteralPath (Join-Path $Here 'server.py')) { $Here } else { Join-Path $env:LOCALAPPDATA 'Relay' }) }
if (-not $ProfileDir) { $ProfileDir = $env:USERPROFILE }
$Target = [IO.Path]::GetFullPath($Target)
$ClaudeDir = Join-Path $ProfileDir '.claude'
$IsThrowaway = [IO.Path]::GetFullPath($ProfileDir).TrimEnd('\') -ne [IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\')
if (-not $TaskName -and -not $IsThrowaway) { $TaskName = 'Relay Server' }
if (-not $DeskTaskName -and -not $IsThrowaway) { $DeskTaskName = 'Relay Desk Helper' }
if (-not $WatchTaskName -and -not $IsThrowaway) { $WatchTaskName = 'Relay Game Watch' }
$FakeBin = $env:RELAY_TEST_FAKE_BIN
$MayInstall = (-not $IsThrowaway) -or [bool]$FakeBin
$StartedAt = [double][DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - 5

. (Join-Path $Here 'Relay-Common.ps1')

function Show-Now {
    $checks = Get-RelayChecks $State $true $true $false $null $true
    Show-RelayChecks $checks
    return $checks
}

if ($Json) {
    $State = Read-State
    $checks = @(Get-RelayChecks $State $true $true $false $null $true)
    # a working plan has no row here: the window's own card says it (app\RelayApp.ps1)
    $rows = @($checks | Where-Object { $_.Id -ne 'plan' -or $_.Status -ne 'OK' } | ForEach-Object { [ordered]@{ id = $_.Id; label = $_.Label; status = $_.Status; note = $_.Note; fix = $_.Fix } })
    # The share of the last 7 days' messages with no recorded pick (pick_record.py, 4 Dec 2026): counts only, read only.
    $picks = $null
    try {
        $pr = Join-Path $Target 'pick_record.py'; $db = Join-Path (Join-Path $Target 'data') 'learning.db'
        if ((Test-Path -LiteralPath $pr) -and (Test-Path -LiteralPath $db)) {
            $pyc = Find-Python
            if ($pyc) {
                $out = & $pyc.Exe -I $pr --health --db $db 2>$null
                if ($LASTEXITCODE -eq 0 -and $out) { $picks = (@($out) -join '') | ConvertFrom-Json }
            }
        }
    } catch { $picks = $null }
    # The parts and which are chosen (data\parts.json; none saved = every part, as an older install had them).
    $chosen = Get-RelayParts
    $partRows = @($RelayParts | ForEach-Object { [ordered]@{ id = $_.Id; name = $_.Name; plain = $_.Plain; on = [bool]$chosen[$_.Id] } })
    [IO.File]::WriteAllText($Json, (ConvertTo-Json @{ checks = $rows; picks = $picks; parts = $partRows } -Depth 4), (New-Object System.Text.UTF8Encoding($false)))
    exit 0
}

Write-Host ''
Write-Host 'Check Relay' -ForegroundColor Green
Write-Host ('Looking at: ' + $Target)
if (-not (Test-Path -LiteralPath (Join-Path $Target 'server.py'))) {
    Write-Host '  Relay is not installed in that folder. Run the setup (Install-Relay.cmd) first.' -ForegroundColor Red
    exit 1
}
$State = Read-State
$Py = Find-Python

function Set-PlanWay {
    $byKey = Test-KeyChosen $Py
    if ($byKey) {
        $a = Read-Answer '  Relay uses your API key. Switch to your Claude plan? (y/N) '
        if ($null -eq $a -or $a -notmatch '^\s*y') { return }
    }
    $st = Invoke-PlanStep $Py $true
    # switched only once the plan works: until then the key they chose stays in charge
    if ($byKey) { if ($st -eq 'ok') { [void](Invoke-PlanHelper $Py @('plan-set', '--relay', $Target, 'on')) }; return }
    if (-not (Set-PlanSwitch $Py $st)) { Warn 'The setting could not be saved.' }
}

if ($Only -eq 'freekey') {
    # Add or change the free-model key (Groq): one tiny free call, then the user variable the provider reads.
    # Exit code: 0 saved (or kept), 2 no such provider, 3 the provider refused the key, 4 it could not be tested, 5 nothing given.
    $pv = @($FreeProviders | Where-Object { $_.Id -eq $Provider })[0]
    if (-not $pv) { Warn 'Give -Provider groq.'; exit 2 }
    $fromWindow = [string]$env:RELAY_FREE_KEY_IN
    Remove-Item -LiteralPath 'Env:RELAY_FREE_KEY_IN' -ErrorAction SilentlyContinue
    if (-not $fromWindow) {
        $res = Invoke-FreeKeyEntry $pv
        if ($res -in 'ok', 'kept') { exit 0 }
        if ($res -eq 'bad') { exit 4 }
        Say 'No key was given. Nothing changed.'; exit 5
    }
    $r = Test-FreeKey $pv.Id $fromWindow
    if ($r.Kind -eq 'ok') { [void](Save-FreeKey $pv.Id $fromWindow); Say ('The ' + $pv.Label + ' key works and is saved (' + $pv.Var + ').'); exit 0 }
    if ($r.Kind -eq 'refused') { Say ($pv.Label + ' does not accept this key. Nothing was saved.'); exit 3 }
    Say ('Could not test the ' + $pv.Label + ' key now (no internet, or the provider is busy). Nothing was saved.'); exit 4
}
if ($Only) {
    Write-Host ''
    if ($Only -eq 'plan') { Set-PlanWay }
    elseif ($Only -eq 'activation') {
        $pyc = Find-Python
        if (-not $pyc) { Warn 'Python was not found, so I cannot activate.' }
        else { & $pyc.Exe -I (Join-Path $Target 'activation.py') --data (Join-Path $Target 'data') }
    } elseif ($Only -eq 'extension') { Invoke-ExtensionStep (Test-ServerUp (Get-ServerPort) 0) $StartedAt $State }
    else { Invoke-ProfileStep $State }
    Write-State $State
    exit 0
}

$checks = Show-Now

if (-not $NoFix) {
    $by = @{}
    foreach ($c in $checks) { $by[$c.Id] = $c }
    $changed = $false
    Write-Host ''
    if ($by['plan'].Status -ne 'OK' -or (Test-KeyChosen $Py)) { Set-PlanWay; $changed = $true }
    if ($by['activation'].Status -eq 'NOT YET' -and $by['activation'].Note -match 'not activated|cancelled|switched off') {
        Write-Host ''
        $a = Read-Answer '  Type your PIN now to unlock Relay on this PC? (Y/n) '
        if ($null -ne $a -and $a -match '^\s*(y|yes)?\s*$') {
            $pyc = Find-Python
            if (-not $pyc) { Warn 'Python was not found, so I cannot activate.' }
            else { & $pyc.Exe -I (Join-Path $Target 'activation.py') --data (Join-Path $Target 'data'); $changed = $true }
        }
    }
    if ($by['server'].Status -eq 'NOT YET') {
        Write-Host ''
        $a = Read-Answer '  Relay is not running. Start it now? (Y/n) '
        if ($null -ne $a -and $a -match '^\s*(y|yes)?\s*$') {
            Start-Hidden 'server'
            if (Test-RelayPart 'desk') { Start-Hidden 'desk' }
            $wait = $(if ($FakeBin -and $env:RELAY_TEST_WAIT) { [int]$env:RELAY_TEST_WAIT } else { 15 })
            $up = Test-ServerUp (Get-ServerPort) $wait
            if ($up) { Say 'Relay is running now.' } else { Warn 'Relay still did not start. Sign out of Windows and in again.' }
            $changed = $true
        }
    }
    # Fix for the sign-in tasks that are missing, switched off or still start through a .vbs (one that starts something else is left; the setup replaces it)
    $fixIds = @($checks | Where-Object { $_.Id -like 'task_*' -and $_.Status -eq 'NOT YET' -and $_.Note -match 'is not there|is switched off|still starts it through' } | ForEach-Object { $_.Id })
    if ($fixIds.Count) {
        Write-Host ''
        $a = Read-Answer '  Set Windows to start Relay as soon as you sign in? (Y/n) '
        if ($null -ne $a -and $a -match '^\s*(y|yes)?\s*$') {
            foreach ($spec in @(Get-RelayTaskSpecs)) {
                if ($fixIds -notcontains $spec.Id) { continue }
                try { Register-RelayStartTask $spec.Name $spec.Role $spec.Description; Say ('Done: Windows now starts "' + $spec.Name + '" when you sign in.') }
                catch { Warn ('Could not add the sign-in task "' + $spec.Name + '" (' + $_.Exception.Message + '). It still starts from the Startup folder, a minute or two after you sign in.') }
            }
            $changed = $true
        }
    }
    $serverUp = Test-ServerUp (Get-ServerPort) 0
    if ($serverUp) {
        try {
            $pz = Invoke-WebRequest -UseBasicParsing -Uri ('http://127.0.0.1:' + (Get-ServerPort) + '/api/pause') -TimeoutSec 2
            if (($pz.Content | ConvertFrom-Json).paused -eq $true) { Say 'Relay is paused. Open Relay on your Desktop and press Start.' }
        } catch { }
    }
    if ($by['extension'].Status -eq 'NOT YET') {
        Write-Host ''
        $a = Read-Answer '  Add Relay to your browser now? I show you each step. (Y/n) '
        if ($null -ne $a -and $a -match '^\s*(y|yes)?\s*$') { Invoke-ExtensionStep $serverUp $StartedAt $State; $changed = $true }
    }
    if ($by['profile'].Status -eq 'NOT YET') {
        Write-Host ''
        $a = Read-Answer '  Put Relay''s short text in your Claude settings now? I copy it, you paste it. (Y/n) '
        if ($null -ne $a -and $a -match '^\s*(y|yes)?\s*$') { Invoke-ProfileStep $State; $changed = $true }
    }
    if ($changed) {
        Write-State $State
        Write-Host ''
        Write-Host 'Checking again...' -ForegroundColor Cyan
        $checks = Show-Now
    }
}

$verdict = Get-Verdict $checks
Write-Host ''
Write-Host $verdict.Line -ForegroundColor $(if ($verdict.Code -eq 0) { 'Green' } else { 'Red' })
exit $verdict.Code
