<#
.SYNOPSIS
  Shows what works and what does not in this Relay (OK, NOT YET, NOT TESTED), and offers to finish what is left.

.DESCRIPTION
  Start menu, "Check Relay". It is the same list the installer ends with. No admin rights. Nothing is changed unless
  you say yes to a question. -NoFix only shows the list. The Relay window uses two more: -Json writes the list to a
  file and changes nothing (with -TestKey it also tests the key and remembers that it works), and -Only does one step.
#>
[CmdletBinding()]
param(
    [string]$Target = '',
    [string]$ProfileDir = '',
    [string]$StartupDir = '',
    [string]$PythonExe = '',
    [switch]$NoFix,
    [string]$Json = '',
    [switch]$TestKey,
    [ValidateSet('', 'key', 'activation', 'extension', 'profile')][string]$Only = ''
)

$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot
if (-not $Target) { $Target = $(if (Test-Path -LiteralPath (Join-Path $Here 'server.py')) { $Here } else { Join-Path $env:LOCALAPPDATA 'Relay' }) }
if (-not $ProfileDir) { $ProfileDir = $env:USERPROFILE }
$Target = [IO.Path]::GetFullPath($Target)
$ClaudeDir = Join-Path $ProfileDir '.claude'
$IsThrowaway = [IO.Path]::GetFullPath($ProfileDir).TrimEnd('\') -ne [IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\')
$FakeBin = $env:RELAY_TEST_FAKE_BIN
$MayInstall = (-not $IsThrowaway) -or [bool]$FakeBin
$StartedAt = [double][DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - 5

. (Join-Path $Here 'Relay-Common.ps1')

function Show-Now {
    $checks = Get-RelayChecks $State '' $true $true $true $false $null $true
    Show-RelayChecks $checks
    return $checks
}

if ($Json) {
    $State = Read-State
    $known = $(if (-not $TestKey -and (Get-SavedVar 'RELAY_ANTHROPIC_API_KEY')) { 'saved' } else { '' })
    $checks = @(Get-RelayChecks $State $known $true $true $true $false $null $true)
    $k = @($checks | Where-Object { $_.Id -eq 'key' })[0]
    if ($TestKey -and $k.Status -ne 'NOT TESTED') { $State.key = $(if ($k.Status -eq 'OK') { 'ok' } else { '' }); Write-State $State }
    $rows = @($checks | ForEach-Object { [ordered]@{ id = $_.Id; label = $_.Label; status = $_.Status; note = $_.Note; fix = $_.Fix } })
    [IO.File]::WriteAllText($Json, (ConvertTo-Json @{ checks = $rows } -Depth 4), (New-Object System.Text.UTF8Encoding($false)))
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
if ($Only) {
    Write-Host ''
    if ($Only -eq 'key') {
        Say 'Change the Anthropic key Relay uses (RELAY_ANTHROPIC_API_KEY).'
        if (Get-SavedVar 'RELAY_ANTHROPIC_API_KEY') { Say 'Your current key stays until the new one passes the test. Relay uses the new one at once, no restart.' }
        $r = Invoke-KeyEntry
        if ($r -eq 'stop') { Say 'No change to the key.' } elseif ($r -in 'ok', 'untested') { $State.key = $r }
    } elseif ($Only -eq 'activation') {
        $pyc = Find-Python
        if (-not $pyc) { Warn 'Python was not found, so I cannot activate.' }
        else { & $pyc.Exe -I (Join-Path $Target 'activation.py') --data (Join-Path $Target 'data') }
    } elseif ($Only -eq 'extension') { Invoke-ExtensionStep (Test-ServerUp (Get-ServerPort) 0) $StartedAt $State }
    else { Invoke-ProfileStep $State }
    Write-State $State
    exit 0
}

Say 'Testing the key takes one tiny call to Anthropic; the other checks stay on this PC.'
$checks = Show-Now

if (-not $NoFix) {
    $by = @{}
    foreach ($c in $checks) { $by[$c.Id] = $c }
    $changed = $false
    $needKey = ($by['key'].Status -eq 'NOT YET')
    if ($needKey -or $by['key'].Status -eq 'NOT TESTED') {
        Write-Host ''
        $a = Read-Answer $(if ($needKey) { '  Add or replace your Anthropic key now? (Y/n) ' } else { '  Test your saved key again now? (Y/n) ' })
        if ($null -ne $a -and $a -match '^\s*(y|yes)?\s*$') {
            if ($needKey) { $r = Invoke-KeyEntry } else { $r = Invoke-KeyStep $false }
            if ($r -eq 'stop') { Say 'No change to the key.' } else { if ($r -in 'ok', 'untested') { $State.key = $r }; $changed = $true }
        }
    }
    if ($by['activation'].Status -eq 'NOT YET' -and $by['activation'].Note -match 'not activated|cancelled|switched off') {
        Write-Host ''
        $a = Read-Answer '  Activate this PC now with your 6-digit PIN? (Y/n) '
        if ($null -ne $a -and $a -match '^\s*(y|yes)?\s*$') {
            $pyc = Find-Python
            if (-not $pyc) { Warn 'Python was not found, so I cannot activate.' }
            else { & $pyc.Exe -I (Join-Path $Target 'activation.py') --data (Join-Path $Target 'data'); $changed = $true }
        }
    }
    if ($by['server'].Status -eq 'NOT YET') {
        Write-Host ''
        $a = Read-Answer '  Start the Relay server now? (Y/n) '
        if ($null -ne $a -and $a -match '^\s*(y|yes)?\s*$') {
            Start-Hidden (Join-Path $Target 'Start-RelayServer.vbs')
            Start-Hidden (Join-Path $Target 'Start-DeskHelper.vbs')
            $wait = $(if ($FakeBin -and $env:RELAY_TEST_WAIT) { [int]$env:RELAY_TEST_WAIT } else { 15 })
            $up = Test-ServerUp (Get-ServerPort) $wait
            if ($up) { Say 'The server answers now.' } else { Warn 'The server still does not answer. Sign out of Windows and in again.' }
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
        $a = Read-Answer '  Do the browser extension steps now? (Y/n) '
        if ($null -ne $a -and $a -match '^\s*(y|yes)?\s*$') { Invoke-ExtensionStep $serverUp $StartedAt $State; $changed = $true }
    }
    if ($by['profile'].Status -eq 'NOT YET') {
        Write-Host ''
        $a = Read-Answer '  Do the Claude Profile text step now? (Y/n) '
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
