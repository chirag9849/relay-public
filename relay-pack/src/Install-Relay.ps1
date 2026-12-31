<#
.SYNOPSIS
  Installs Relay on this PC for the current user. Safe to run again.

.DESCRIPTION
  Run it from the RelayPack folder:
      powershell -ExecutionPolicy Bypass -File .\Install-Relay.ps1
  It guides you: what will happen, then numbered steps ("Step 3 of 13"), each with one plain line before it and
  one result line after it, and at the end a list of what works and what does not (OK, NOT YET, NOT TESTED).
  If Python 3.11 or newer is missing, it installs it with winget.
  It first activates Relay on this PC with your PIN (not asked again on an update).
  Relay picks models on your own Claude plan: it checks that Claude Code is there and signed in (and helps with both),
  and no key is needed. It then sets up the Relay server, the hooks, the desk
  helper, the Startup shortcuts and the Claude Code settings. On a first install it asks which parts you want
  (Claude Code, the helpers, the desktop app chip, the browser chip; all are ticked), and the Relay window adds or
  removes them later. It lists the extra tools and plugins that are missing and
  asks once before it installs them. claude-mem (memory across sessions) is optional, in three tiers: full, light or
  left out; the one that fits this PC's memory is taken unless -ClaudeMem or the setup window says otherwise. The browser extension and the Claude Profile text are done by you, one at a time.
  "Check Relay" (Start menu) shows the same list any time and finishes what is left.

  Relay-Setup.exe runs this same script hidden with RELAY_SETUP_UI=1. It then also writes "##relay " lines (the steps,
  each question, the end result) and takes each answer from one line of its input.

  The parameters below exist so the installer can be tested in a throwaway folder. The defaults are the real places.
#>
[CmdletBinding()]
param(
    [string]$Target = '',          # where Relay is installed (default: %LOCALAPPDATA%\Relay)
    [string]$ProfileDir = '',      # the folder that holds .claude (default: your user profile)
    [string]$StartupDir = '',      # the Windows Startup folder (default: the real one)
    [string]$DesktopDir = '',      # where the "Relay" shortcut goes (default: your Desktop)
    [string]$StartMenuDir = '',    # where the "Relay" and "Check Relay" shortcuts go (default: your Start menu programs)
    [string]$PythonExe = '',       # use this Python instead of looking for one
    [switch]$SkipKey,              # for updates (updater.py) and tests: ask nothing about the Claude plan
    [switch]$NoStart,              # do not start the server and desk helper
    [switch]$NoPlugins,            # do not install the plugins (an update run by updater.py still does)
    [ValidateSet('', 'Full', 'Light', 'Off')][string]$ClaudeMem = '',   # claude-mem's tier (default: the saved choice, else what fits this PC)
    [switch]$NoTools,              # install no tools: Python, Git, Node.js, Bun, uv, Claude Code, MarkItDown
    [switch]$NoExtension,          # skip the two by-hand steps: the browser extension and the Profile text
    [switch]$NoShare,              # turn shared learning off (it is on by default)
    [ValidateSet('', 'yes', 'no')][string]$FreeModels = '',   # the free-models choice, asked on a first install; yes takes the keys from GROQ_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY in the environment
    [string]$Parts = '',           # the parts you choose: all, none, or names like code,extras,desk,browser (default: asked on a first install, the saved choice kept on an update)
    [string]$TaskName = '',        # the sign-in task that starts the server (default: "Relay Server"; none in a throwaway run)
    [string]$DeskTaskName = '',    # the sign-in task that starts the desk helper (default: "Relay Desk Helper"; none in a throwaway run)
    [string]$WatchTaskName = ''    # the sign-in task that starts the game watcher, where it is installed (default: "Relay Game Watch"; none in a throwaway run)
)

$ErrorActionPreference = 'Stop'
# The setup window (see above). The variable is removed at once: the server, the tools and a later update never get it.
$SetupUi = ($env:RELAY_SETUP_UI -eq '1')
if ($SetupUi) {
    Remove-Item Env:RELAY_SETUP_UI
    try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false) } catch { }
    try { [Console]::InputEncoding = New-Object Text.UTF8Encoding($false) } catch { }
}
if (-not $Target)     { $Target = Join-Path $env:LOCALAPPDATA 'Relay' }
if (-not $ProfileDir) { $ProfileDir = $env:USERPROFILE }
if (-not $StartupDir) { $StartupDir = [Environment]::GetFolderPath('Startup') }
if (-not $DesktopDir) { $DesktopDir = [Environment]::GetFolderPath('Desktop') }
$Target = [IO.Path]::GetFullPath($Target)
$ClaudeDir = Join-Path $ProfileDir '.claude'
$Here = $PSScriptRoot
# A -ProfileDir that is not your own profile means a throwaway test run: nothing real is installed or opened then.
$IsThrowaway = [IO.Path]::GetFullPath($ProfileDir).TrimEnd('\') -ne [IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\')
if (-not $TaskName -and -not $IsThrowaway) { $TaskName = 'Relay Server' }
if (-not $DeskTaskName -and -not $IsThrowaway) { $DeskTaskName = 'Relay Desk Helper' }
if (-not $WatchTaskName -and -not $IsThrowaway) { $WatchTaskName = 'Relay Game Watch' }
if (-not $StartMenuDir) {
    $StartMenuDir = $(if ($IsThrowaway) { Join-Path $ProfileDir 'StartMenu\Programs' } else { [Environment]::GetFolderPath('Programs') })
}
$FakeBin = $env:RELAY_TEST_FAKE_BIN      # tests only: a folder of fake tools. While it is set, no other tool is run.
$MayInstall = (-not $IsThrowaway) -or [bool]$FakeBin
$StartedAt = [double][DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - 5

. (Join-Path $Here 'Relay-Common.ps1')

function Send-Final([int]$Code, [string]$Line, [string]$Why, $Checks = @()) {
    # The last "##relay " line of the setup window: always sent, also after an error.
    if (-not $SetupUi) { return }
    $rows = @($Checks | ForEach-Object { [ordered]@{ id = [string]$_.Id; label = [string]$_.Label; status = [string]$_.Status
        note = [string]$_.Note; fix = [string]$_.Fix; blocking = [bool](Test-CheckBlocks $_) } })
    $open = [bool]($script:FilesCopied -and (Test-ClaudeAppRunning))
    Send-Relay ([ordered]@{ t = 'final'; code = $Code; installed = ($Code -eq 0); line = $Line; why = $Why
        claude_open = $open; target = $Target; port = (Get-ServerPort); checks = $rows })
}

# ---- the numbered steps: the total is counted from this list
$StepIds = @('python', 'activate', 'plan', 'copy', 'shortcuts', 'settings', 'agents', 'claudemd', 'skills', 'tools', 'start')
if (-not $NoExtension) { $StepIds += @('extension', 'profile') }
$StepTotal = $StepIds.Count
$script:FilesCopied = $false
$script:StoppedProcs = $false   # Stop-RelayProcesses stopped the server or desk helper: start them again if the setup stops
$script:InstalledTools = $false
$script:ActivationOk = $false
$script:ServerUp = $false
$script:PlanState = 'untested'                   # what the plan step found; the switch is written after the copy
$State = Read-State
$memPicked = $ClaudeMem.ToLowerInvariant()      # '' = the person has not picked a tier in this run
if ($memPicked) { $State.claudemem = $memPicked }
$script:MemHere = $null                          # is claude-mem on this PC already (asked once, for the setup window)
$script:Failed = @()                             # a step that did not work and has no check of its own
function Add-Failed([string]$Id, [string]$Label, [string]$Note) { $script:Failed += New-Check $Id $Label 'NOT YET' $Note 'Run the setup again.' }
# The version stamp is copied last. A first install that was cut half way has its chosen parts but no stamp: it is done again.
$isUpdate = (Test-Path -LiteralPath (Join-Path $Target 'config.json')) -and ((Test-Path -LiteralPath (Join-Path $Target 'pack_version.json')) -or
    -not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'Relay\pack_version.json')) -or -not (Test-Path -LiteralPath (Join-Path $Target 'data\parts.json')))
# The free-models step is on a first install only: an update has no such step, never asks again and never changes the choice.
# -SkipKey means a run that is not a person's first install (updater.py, tests): it has the step only when -FreeModels is given.
$askFree = (-not $isUpdate) -and ((-not $SkipKey) -or [bool]$FreeModels)
if ($askFree) { $StepIds = @($StepIds[0..2]) + @('freemodels') + @($StepIds[3..($StepIds.Count - 1)]); $StepTotal = $StepIds.Count }
# updater.py always passes -SkipKey -NoPlugins -NoExtension. That is an update, and it gets the plugins too.
$fromUpdater = $isUpdate -and $SkipKey -and $NoPlugins -and $NoExtension
$offerPlugins = (-not $NoPlugins) -or $fromUpdater

# ---- the parts you choose (owner, 10 Dec 2026): asked on a first install, kept on an update (data\parts.json). An install
# made before parts existed had every part, so on its first update every part stays. -Parts sets them in any run.
$partsGiven = $null
if ($Parts) {
    try { $partsGiven = ConvertFrom-RelayPartText $Parts }
    catch {
        $bad = $_.Exception.Message + ' Nothing was changed.'
        Write-Host ('  ' + $bad) -ForegroundColor Red
        Send-Final 2 $bad $bad
        exit 2
    }
}
$partsBefore = $(if ($isUpdate) { Get-RelayParts } else { $null })
$askParts = (-not $isUpdate) -and (-not $SkipKey) -and (-not $partsGiven)
$RelayPartsNow = $(if ($partsGiven) { $partsGiven } elseif ($isUpdate) { $partsBefore } else { New-RelayPartSet $true })
function Set-PartSteps {
    # The step list follows the chosen parts, so "Step N of M" stays true after the parts step.
    $ids = @('python', 'activate', 'plan')
    if ($askFree) { $ids += 'freemodels' }
    if ($askParts) { $ids += 'parts' }
    $ids += @('copy', 'shortcuts')
    if ($RelayPartsNow['code']) { $ids += 'settings' }
    if ($RelayPartsNow['extras']) { $ids += @('agents', 'claudemd', 'skills') }
    $ids += @('tools', 'start')
    if (-not $NoExtension) {
        if ($RelayPartsNow['browser']) { $ids += 'extension' }
        if ($RelayPartsNow['browser'] -or $RelayPartsNow['desk']) { $ids += 'profile' }
    }
    $script:StepIds = $ids
    $script:StepTotal = $ids.Count
}
Set-PartSteps

$StepTitles = @{
    python = 'Looking for Python 3.11 or newer'
    activate = $(if (Test-PublicEdition (Join-Path $Here 'Relay')) { 'Activation' } else { 'Activating Relay on this PC (your PIN)' })
    plan = 'How Relay chooses models'
    freemodels = $FreeTitle
    parts = 'Which parts of Relay you want'
    copy = ('Copying Relay to ' + $Target)
    shortcuts = 'Making the shortcuts'
    settings = 'Adding Relay to your Claude Code settings (your own entries are kept)'
    agents = 'Installing the helper agents (only where you do not already have one of that name)'
    claudemd = 'Adding Relay''s working rules to your CLAUDE.md'
    skills = 'Installing two skills (each only if you do not have one of that name)'
    tools = 'Extra tools and plugins Relay works with'
    start = 'Starting Relay'
    extension = 'The Brave or Chrome extension (the chip on claude.ai)'
    profile = 'Text for the Claude desktop app Chat tab and claude.ai'
}
function Send-Plan {
    # The step list for the setup window: at the start, and again when the parts choice changes it.
    if (-not $SetupUi) { return }
    $src = Join-Path $Here 'Relay'
    $edition = $(if (Test-PublicEdition $src) { 'public' } else { Get-CopyKind $src })
    $steps = @($StepIds | ForEach-Object { [ordered]@{ id = $_; title = $StepTitles[$_] } })
    if ($null -eq $script:MemHere) { $script:MemHere = [bool]($MayInstall -and $offerPlugins -and -not $fromUpdater -and @(Get-PluginIds) -contains $MemPlugin) }
    $pc = Get-PcSize
    $tier = $(if ($memPicked) { $memPicked } elseif ($script:MemHere) { Get-ClaudeMemTier } else { Get-MemoryChoice $State })
    Send-Relay ([ordered]@{ t = 'plan'; edition = $edition; update = [bool]$isUpdate; steps = $steps
        pc = [ordered]@{ words = $pc.Words; best = $pc.Best; tier = $tier; has = $script:MemHere } })
}
function Step([string]$Id, [string]$Plain) {
    $script:StepNow = $Id
    if ($SetupUi) { Send-Relay ([ordered]@{ t = 'step'; id = $Id }) }
    Write-Host ''
    Write-Host ("Step {0} of {1}: {2}" -f ($StepIds.IndexOf($Id) + 1), $StepTotal, $StepTitles[$Id]) -ForegroundColor Cyan
    if ($Plain) { Say $Plain }
}
function Send-Result([string]$Text) {
    if ($SetupUi) { Send-Relay ([ordered]@{ t = 'result'; id = $script:StepNow; text = $Text }) }
}
function Result([string]$Text, [switch]$Warn) {
    if ($Warn) { Warn ('Result: ' + $Text) } else { Write-Host ('  Result: ' + $Text) -ForegroundColor Green }
    Send-Result $Text
}

function Show-EndBlock([int]$Code, [string]$Why, [string]$Fix, $Checks) {
    # The console's end block, so nobody can miss whether it worked (the setup window has its own last page).
    $rule = '=' * 60
    if ($Code -eq 0) {
        $color = 'Green'
        $words = @('DONE. RELAY IS INSTALLED.', $(if ($script:PlanState -in 'ok', 'untested', $null) { 'You are finished. You can close this window.' } else { 'One thing is left: your Claude plan. See the last line.' }))
    } else {
        $color = 'Red'
        $words = @($(if ($isUpdate -and -not $script:FilesCopied) { 'NOT FINISHED. RELAY WAS NOT UPDATED.' } else { 'NOT FINISHED. RELAY IS NOT INSTALLED YET.' }))
        $bad = @($Checks | Where-Object { Test-CheckBlocks $_ })
        if ($Why) { $words += ('Why: ' + $Why) }
        else { foreach ($c in $bad) { $words += ('Why: ' + $c.Label + ': ' + $c.Note) } }
        if ($Fix) { $words += ('What to do: ' + $Fix) }
        else { foreach ($c in @($bad | Where-Object { $_.Fix })) { $words += ('What to do: ' + $c.Fix) } }
        $words += 'Run the setup again when that is done. What is done is kept.'
    }
    Write-Host $rule -ForegroundColor $color
    foreach ($w in $words) { Write-Host $w -ForegroundColor $color }
    Write-Host $rule -ForegroundColor $color
}

function Show-Final([bool]$Early, [string]$Why, [string]$Fix = '') {
    # The list, the notes, the end block and the one last line. Returns the exit code.
    Write-State $State
    $checks = Get-RelayChecks $State (-not $NoStart) (-not $NoTools) $script:ActivationOk $script:Py $offerPlugins
    $failedIds = @($script:Failed | ForEach-Object { $_.Id })
    $checks = @($checks | Where-Object { $failedIds -notcontains $_.Id }) + $script:Failed
    # an update: the two by-hand steps were done (or left) on the first install, before this list existed
    if ($fromUpdater) { $checks = @($checks | Where-Object { $_.Status -eq 'OK' -or $_.Id -notin 'extension', 'profile' }) }
    Show-RelayChecks $checks
    $verdict = Get-Verdict $checks
    # updater.py reads any code but 0 as "half updated", and the files are in place here: the list says what is not OK
    if ($fromUpdater -and -not $Early) { $verdict = @{ Line = ''; Code = 0 } }
    if ($Early -and -not $script:FilesCopied -and $isUpdate) {
        $verdict = @{ Line = ('The update did not finish. ' + $Why + ' The old version of Relay is still in place. Open Relay on the Desktop and press Update again.'); Code = 1 }
    } elseif ($Early -and -not $script:FilesCopied) {
        $verdict = @{ Line = ('Relay is NOT installed yet. ' + $Why + ' Run the setup again; what is done is kept.'); Code = 1 }
    } elseif ($Early -and $verdict.Code -eq 0) {
        $verdict = @{ Line = ('Relay is NOT fully installed: ' + $Why + ' Run the setup again; what is done is kept.'); Code = 1 }
    }
    Write-Host ''
    if ($script:FilesCopied) {
        if ($script:InstalledTools) { Say 'Terminal windows that were open before this setup do not know the new tools yet: close them and open them again when you next need one.' }
        if (Test-ClaudeAppRunning) {
            Say 'The Claude app is open. Relay''s Code tab add-on and tools load only when the app starts. When you have read this list:'
            Say '  1. Quit Claude completely: click its icon in the tray at the bottom right of the screen (or File, then Quit).'
            Say '     Closing its window is not enough. I have not closed it for you.'
            Say '  2. Open Claude again.'
        } else {
            Say 'The Claude app is not open, so there is nothing to restart: Relay loads when you open it.'
        }
        Say 'Claude Code chats that are already open pick up Relay from your next message; no new chat is needed.'
        if ($RelayPartsNow['browser'] -or $RelayPartsNow['desk']) { Say 'Humanize: click it under a Claude answer and your own ChatGPT makes it sound human.' }
        if ($RelayPartsNow['browser']) { Say 'The extension may open claude.ai and chatgpt.com. chatgpt.com is used only when you click Humanize.' }
        Say 'To pause Relay: see README.txt. To remove it:'
        Say ('  powershell -ExecutionPolicy Bypass -File "' + (Join-Path $Target 'Uninstall-Relay.ps1') + '"')
        Write-Host ''
    }
    $color = $(if ($verdict.Code -eq 0) { 'Green' } else { 'Red' })
    $reason = $(if ($Early) { $Why } else { '' })
    if (-not ($SetupUi -or $fromUpdater)) { Show-EndBlock $verdict.Code $reason $Fix $checks }
    if ($fromUpdater -and $verdict.Code -eq 0) { Write-Host 'The new Relay files are in place. The updater finishes the update next.' -ForegroundColor $color }
    else { Write-Host $verdict.Line -ForegroundColor $color }
    # the last thing said: what is left when the plan has not answered
    if ($verdict.Code -eq 0 -and $script:PlanState -and $script:PlanState -notin 'ok', 'untested') {
        Write-Host $(if (-not (Test-PlanOn $py)) { 'Relay cannot use your Claude plan yet, so it goes on as before. Open "Check Relay" in the Start menu to finish.' }
            elseif ($fromUpdater) { $PlanNotYet } elseif ($script:PlanState -in 'signed_out', 'not_found') { $PlanLater } else { $PlanNotYet }) -ForegroundColor Yellow
    }
    if ($script:ErrorWords) { $reason = $script:ErrorWords }
    Send-Final $verdict.Code $verdict.Line $reason $checks
    return $verdict.Code
}

function Restart-StoppedRelay {
    # The server and desk helper were stopped for the copy: a setup that stops starts them again (the same calls as the last step).
    if (-not $script:StoppedProcs) { return }
    $script:StoppedProcs = $false
    foreach ($v in @('server') + @($(if ($RelayPartsNow['desk']) { 'desk' }))) {
        try { Start-Hidden $v } catch { }
    }
}

function Stop-Install([string]$Why, [string]$Fix = '') {
    Write-Host ''
    Write-Host ('  ' + $Why) -ForegroundColor Red
    if ($Fix) { Say $Fix }
    Restart-StoppedRelay
    $code = Show-Final $true $Why $Fix
    exit $code
}

function Read-InstallAnswer([string[]]$Missing = @(), [bool]$Memory = $false) {
    # $null when nobody can answer: an unattended run never waits and never installs these on its own.
    # $Memory: the setup window may add the tier the person picked to its answer ("y light").
    return (Read-Answer '  Install these so Relay works the same as on the sender''s PC? (Y/n) ' 'tools' @{ missing = $Missing; memory = $Memory })
}

$MarkItDownCommand = 'uv tool install "markitdown[all]"'

function Show-PluginCommands($List) {
    foreach ($pl in $List) {
        Say ('  claude plugin marketplace add ' + $pl.Market)
        Say ('  claude plugin install ' + $pl.Install)
    }
}

function Show-LaterCommands($Tools, [bool]$MarkItDown, $PluginList) {
    Say 'To get them later, run the Relay Kit installer again, or run these in a new PowerShell window:'
    foreach ($t in $Tools) { Say ('  ' + (Get-WingetCommand $t.Id)) }
    if ($MarkItDown) { Say ('  ' + $MarkItDownCommand) }
    Show-PluginCommands $PluginList
}

function Install-MarkItDown {
    Now 'Installing MarkItDown (lets Claude read Word, PowerPoint, Excel and PDF files)'
    $uv = Find-Tool 'uv'
    if ($uv -and (Invoke-Tool $uv @('tool', 'install', 'markitdown[all]'))) {
        # puts uv's tool folder on your PATH, so Claude can run markitdown. Its "restart your shell" line is hidden.
        $null = Invoke-Tool $uv @('tool', 'update-shell')
        Update-ToolPath
        $script:InstalledTools = $true
    } else { Warn ('MarkItDown: not installed. Run this later in a new PowerShell window: ' + $MarkItDownCommand) }
}

function Install-Plugins($List) {
    $claude = Find-Tool 'claude'
    if (-not $claude) {
        Warn 'The "claude" command was not found. Run these yourself later in a new PowerShell window:'
        Show-PluginCommands $List
        return
    }
    $have = @(Get-PluginIds)       # asked again: claude may have been installed only a moment ago
    $markets = @(Get-ClaudeList @('plugin', 'marketplace', 'list', '--json'))
    foreach ($pl in $List) {
        if ($have -contains $pl.Install) { continue }
        $marketName = ($pl.Install -split '@')[1]
        Now ('Installing the ' + $pl.Label)
        if (-not @($markets | Where-Object { $_.name -eq $marketName -or $_.repo -eq $pl.Market }).Count) {
            Say ('claude plugin marketplace add ' + $pl.Market)
            if (-not (Invoke-Tool $claude @('plugin', 'marketplace', 'add', $pl.Market))) { Warn 'The marketplace was not added; trying the install anyway.' }
        }
        Say ('claude plugin install ' + $pl.Install)
        if (-not (Invoke-Tool $claude @('plugin', 'install', $pl.Install))) {
            Warn ('That install did not finish. Run these yourself later: claude plugin marketplace add ' + $pl.Market + ' and then: claude plugin install ' + $pl.Install)
        }
    }
}

function Set-ClaudeMemChoices([string]$Folder, [string]$Tier, [bool]$Picked) {
    # New settings get the sender's choices and the tier's. Settings that are already there change only when the person
    # picked the tier, and then only in the tier's own keys ('full' takes Light's values out again: claude-mem's own
    # defaults apply). Usage sharing is in telemetry.json (claude-mem ignores it without an installId).
    $settingsFile = Join-Path $Folder 'settings.json'
    $new = -not (Test-Path -LiteralPath $settingsFile)
    if ($env:CLAUDE_MEM_DATA_DIR -or -not ($new -or $Picked)) { return }
    try {
        New-Item -ItemType Directory -Force -Path $Folder | Out-Null
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        $s = $(if ($new) { [pscustomobject]@{ CLAUDE_MEM_MODEL = 'haiku' } } else { Get-Content -Raw -Encoding UTF8 -LiteralPath $settingsFile | ConvertFrom-Json })
        foreach ($k in $ClaudeMemLight.Keys) {
            if ($Tier -eq 'light') { $s | Add-Member -NotePropertyName $k -NotePropertyValue $ClaudeMemLight[$k] -Force }
            elseif ($k -ne 'CLAUDE_MEM_MODEL' -and $s.$k -eq $ClaudeMemLight[$k]) { $s.PSObject.Properties.Remove($k) }
        }
        [IO.File]::WriteAllText(($settingsFile + '.relay-tmp'), (ConvertTo-Json -InputObject $s -Depth 20), $utf8)
        Move-Item -LiteralPath ($settingsFile + '.relay-tmp') -Destination $settingsFile -Force
        Now $(if ($Tier -eq 'light') { 'claude-mem: set to Light memory.' } elseif ($new) { 'claude-mem: set its memory model to Haiku.' } else { 'claude-mem: set to Full memory.' })
        if (-not $new) { return }
        $sharingFile = Join-Path $Folder 'telemetry.json'
        if (-not (Test-Path -LiteralPath $sharingFile)) {
            $choice = [ordered]@{ enabled = $false; installId = [guid]::NewGuid().ToString()
                                  decidedAt = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
            [IO.File]::WriteAllText($sharingFile, ($choice | ConvertTo-Json), $utf8)
            Now 'claude-mem: turned its usage sharing off.'
        }
    } catch { Warn ('Could not write the claude-mem settings in ' + $Folder + '. They were not changed.') }
}

function Stop-RelayProcesses([string]$Folder) {
    # Stops only the server and desk helper that run from this install folder.
    $serverNeedle = (Join-Path $Folder 'server.py')
    $helperNeedle = (Join-Path $Folder 'deskhelper\DeskHelper.ps1')
    $found = 0
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
    foreach ($p in $all) {
        if (-not $p.CommandLine -or $p.ProcessId -eq $PID) { continue }
        $hit = $false
        if ($p.Name -match '^pythonw?\.exe$' -and $p.CommandLine.IndexOf($serverNeedle, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $hit = $true }
        if ($p.Name -match '^powershell\.exe$' -and $p.CommandLine.IndexOf($helperNeedle, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $hit = $true }
        if ($hit) {
            # Its Python children too: one started by old code through a folder link names the real path and keeps the port.
            $kids = @($all | Where-Object { $_.ParentProcessId -eq $p.ProcessId -and $_.Name -match '^pythonw?\.exe$' -and $_.CreationDate -ge $p.CreationDate })
            foreach ($q in @($p) + $kids) {
                try { Stop-Process -Id $q.ProcessId -Force -ErrorAction Stop; $found++ } catch { }
            }
        }
    }
    return $found
}

# Register-RelayStartTask (the sign-in task, rule 205), New-StartupShortcut and Test-OwnShortcut are in Relay-Common.ps1,
# shared with Check-Relay.ps1 and Relay-Parts.ps1.

function New-RelayShortcut([string]$Path) {
    # "Relay": opens the Relay window (status, Pause or Start, Update, Setup checks).
    $lnk = Get-RelayLink $Path
    $l = Get-RelayLaunch 'app'      # powershell.exe runs app\RelayApp.ps1 hidden: no VBScript, no black window behind the Relay window
    $lnk.TargetPath = $l.Exe
    $lnk.Arguments = $l.Arguments
    $lnk.WorkingDirectory = $Target
    $lnk.WindowStyle = 7
    $lnk.IconLocation = Join-Path $Target 'app\relay.ico'
    $lnk.Description = 'Relay: status, updates and setup'
    $lnk.Save()
}

function Copy-Whole([string]$From, [string]$To) {
    # Copies under a temporary name, then moves it into place: a file is either the old one or the whole new one.
    $tmp = $To + '.relay-tmp'
    Copy-Item -LiteralPath $From -Destination $tmp -Force
    for ($try = 1; $true; $try++) {        # a scanner or the server may hold the file for a moment
        try { Move-Item -LiteralPath $tmp -Destination $To -Force -ErrorAction Stop; break }
        catch { if ($try -ge 3) { throw }; Start-Sleep -Milliseconds 400 }
    }
}

# ---------------------------------------------------------------- the start
Write-Host ''
Write-Host 'Relay Kit installer' -ForegroundColor Green
if ($fromUpdater) {
    Write-Host 'Updating Relay. Keep this window open until the update says it is finished.'
    Write-Host ('Installing into: ' + $Target)
} else {
    Write-Host 'It saves Claude usage by suggesting the right model (Haiku, Sonnet or Opus) for each message.'
    Write-Host ('Installing into: ' + $Target)
    if (-not $SetupUi) {
        Write-Host ''
        Write-Host 'Which model is which' -ForegroundColor Cyan
        Say 'Haiku: small and quick, for simple questions.'
        Say 'Sonnet: the everyday one.'
        Say 'Opus: the strongest, uses up your plan fastest.'
        Say 'You do not have to know which to use: Relay tells you on every message.'
    }
    if (-not $env:RELAY_SETUP_INTRO) {
        Write-Host ''
        Write-Host 'What will happen' -ForegroundColor Cyan
        Say ("This installer has $(if ($askParts) { 'up to ' })$StepTotal steps and takes about 10 minutes (longer if tools have to be downloaded).")
        Say 'Before each step I say what it does, and after it I say what happened.'
        Say 'Have ready:'
        if (-not (Test-PublicEdition (Join-Path $Here 'Relay'))) { Say '  - Your PIN (the one you used for the download, like ABCD-2345; an older one has 6 digits). You type it once more here.' }
        Say '  - A paid Claude plan (Pro, Max, Team or Enterprise). Relay runs on it and uses almost nothing.'
        if (-not $NoExtension) { Say '  - Brave or Chrome, and a Claude account signed in on claude.ai, for the two steps you do by hand near the end.' }
        Say 'KEEP THIS WINDOW OPEN until it says "Relay is installed."'
        Say 'Windows or a tool may print a line like "restart your shell". Ignore it: it is not needed during this setup.'
        Say 'If you stop part way, run the setup again. What is done is kept and finished steps are skipped.'
    }
}

try {
    Send-Plan
    # ------------------------------------------------------------ 1. Python
    Step 'python' 'Relay runs on Python. I look for it, and install it with winget if it is missing.'
    $py = Find-Python
    if (-not $py -and $MayInstall -and -not $NoTools) {
        Update-ToolPath
        $py = Find-Python
        $winget = Find-Tool 'winget'
        if (-not $py -and $winget) {
            Say 'Python 3.11 or newer was not found.'
            Now 'Installing Python 3.14 (a minute or two)'
            $null = Invoke-Tool $winget (Get-WingetArgs 'Python.Python.3.14')
            Update-ToolPath
            $usual = @()
            if (-not $FakeBin) { $usual = @(Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\python.exe') }
            $py = Find-Python $usual
        }
    }
    $script:Py = $py
    if (-not $py) {
        Write-Host '  Python 3.11 or newer was not found, so I stopped. Nothing was changed.' -ForegroundColor Red
        Write-Host '  Install it with this command, then run this installer again:'
        Write-Host '      winget install -e --id Python.Python.3.12'
        Write-Host '  (or download it from https://www.python.org/downloads/ and tick "Add python.exe to PATH").'
        $code = Show-Final $true 'Python 3.11 or newer is missing.' 'Run: winget install -e --id Python.Python.3.12'
        exit $code
    }
    $pythonw = Join-Path (Split-Path $py.Exe -Parent) 'pythonw.exe'
    if (-not (Test-Path -LiteralPath $pythonw)) { $pythonw = $py.Exe }
    Result ('Python ' + $py.Version + ' found at ' + $py.Exe)

    $helper = Join-Path $Here 'relay_setup.py'
    $source = Join-Path $Here 'Relay'
    if (-not (Test-Path -LiteralPath $helper) -or -not (Test-Path -LiteralPath (Join-Path $source 'server.py'))) {
        Stop-Install 'This installer must stay inside the RelayPack folder (it needs the Relay folder next to it). Stopped.'
    }

    # ------------------------------------------------------------ 2. Activation (before anything on this PC changes)
    # Public edition (Relay\edition.json says public, no activation_policy.json): no PIN, nothing to check.
    $publicEdition = Test-PublicEdition $source
    if ($publicEdition) { $actPlain = 'This is the public edition. It needs no PIN and no activation.' }
    else { $actPlain = 'Relay works only on a PC that was activated with your one-time PIN. Nothing else changes before this works.' }
    Step 'activate' $actPlain
    if ($publicEdition) {
        $script:ActivationOk = $true
        Result 'Public edition: no activation needed'
    } else {
        # Not captured, so the questions show. The PIN is typed straight into Python: never on a command line or in a file.
        # In the setup window Python writes its own "##relay " question and reads the answer from the same input.
        if ($SetupUi) { $env:RELAY_SETUP_UI = '1' }
        & $py.Exe -I (Join-Path $source 'activation.py') --data (Join-Path $Target 'data')
        if ($SetupUi) { Remove-Item Env:RELAY_SETUP_UI -ErrorAction SilentlyContinue }
        if ($LASTEXITCODE -ne 0) {
            Stop-Install 'Relay was not activated, so I stopped. Nothing was installed or changed.' 'Check the PIN (8 characters like ABCD-2345, or 6 digits for an older PIN, from the person who invited you) and run the setup again.'
        }
        $script:ActivationOk = $true
        Result 'This PC is activated.'
    }

    # ------------------------------------------------------------ 3. The person's own Claude plan
    Step 'plan' 'Relay chooses a model for each message using your own Claude plan. On Claude Pro, 15,000 messages use about 1% of your week. You will run out of things to say first.'
    if (Test-KeyChosen $py) {
        $script:PlanState = $null
        Result 'Relay uses your API key. This setup leaves that as it is.'
    } else {
        $script:PlanState = Invoke-PlanStep $py (-not $SkipKey)
        if (Get-SavedVar 'RELAY_ANTHROPIC_API_KEY') {
            Say 'Relay no longer needs or uses your saved Anthropic key. It stays on this PC.'
        }
        Result $(if ($script:PlanState -eq 'ok') { 'Relay uses your own Claude plan.' } else { $PlanWords[$script:PlanState] })
    }

    $fm = @{ Choice = 'skip'; Keys = 0 }
    $isOwnerCopy = ((Get-CopyKind $source) -eq 'owner')   # no activation_policy.json: default yes; a friend copy: default no
    if ($askFree) {
        Step 'freemodels' 'This is your choice. Set it up now or skip it; nothing is changed unless you say yes.'
        $fm = Invoke-FreeModelsChoice $FreeModels $isOwnerCopy
        if ($fm.Choice -ne 'yes') { Result 'left off. You can switch it on any time in the Relay window.' }
        elseif ($fm.Keys -gt 0) { Result ('' + $fm.Keys + ' free key(s) ready. It is switched on once Relay''s files are copied.') }
        else { Result 'no working free key, so it stays off. Add a key any time in the Relay window.' }
    } elseif ($State.free -and -not $fromUpdater) {
        # a yes from a setup that stopped before it could switch them on (this run is an "update", so it does not ask again)
        $script:FreeKeyNames = @($State.free -split ',' | Where-Object { $_ -eq 'groq' })
        $fm = @{ Choice = 'yes'; Keys = @($script:FreeKeyNames).Count }
    }

    # ------------------------------------------------------------ 3c. Which parts (a first install only)
    if ($askParts) {
        Step 'parts' 'Relay itself (with its window and its model advice) is always installed. You choose the rest. All are ticked; you can add or remove any of them later in the Relay window.'
        $picked = Read-RelayPartsChoice $RelayPartsNow
        if ($null -eq $picked) {
            # A window that can ask got no answer: its input was closed. Nothing is installed that nobody chose.
            if (Test-CanAsk) { Stop-Install 'The setup was stopped before the parts were chosen. Nothing was copied.' 'Run the setup again.' }
            Say 'This window cannot ask questions, so every part is installed.'
        } else { $RelayPartsNow = $picked }
        $partNames = @($RelayParts | Where-Object { $RelayPartsNow[$_.Id] } | ForEach-Object { $_.Name })
        $stepsBefore = $StepIds -join ','
        Set-PartSteps
        if (($StepIds -join ',') -ne $stepsBefore) { Send-Plan }
        Result ($(if ($partNames.Count) { 'installing ' + ($partNames -join ', ') } else { 'no extra part, Relay itself only' }) + '. That makes ' + $StepTotal + ' steps in all.')
    }

    # ------------------------------------------------------------ 4. Copy files
    Step 'copy' 'Puts Relay''s program files in its own folder. Your own settings and your data are never overwritten.'
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    if (-not $fromUpdater) {      # the updater holds this lock itself while it runs this script
        # Held open until this process ends, so it is gone even when the setup is stopped half way.
        try {
            $lockFile = Join-Path $Target 'data\update.lock'
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $lockFile) | Out-Null
            if ((Test-Path -LiteralPath $lockFile) -and ((Get-Date) - (Get-Item -LiteralPath $lockFile).LastWriteTime).TotalMinutes -ge 30) { Remove-Item -LiteralPath $lockFile -Force }
            $script:UpdateLock = New-Object IO.FileStream($lockFile, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None, 1, [IO.FileOptions]::DeleteOnClose)
        } catch {
            if (Test-Path -LiteralPath $lockFile) { Stop-Install 'Relay is already updating. Wait for it to finish, then press Try again.' }
            throw      # no lock there: the folder itself cannot be written to
        }
    }
    $tray = Join-Path $Target 'tray.py'     # the server is ended below: its icon goes first, so no dead one stays
    if ($script:Py -and (Test-Path -LiteralPath $tray)) { try { & $script:Py.Exe $tray --close | Out-Null } catch { } }
    $stopped = Stop-RelayProcesses $Target
    if ($stopped -gt 0) { $script:StoppedProcs = $true; Say 'Closed Relay first, so its files can be updated.' }
    $keepIfPresent = @('config.json', 'deskhelper\config.json')
    $freshConfig = -not (Test-Path -LiteralPath (Join-Path $Target 'config.json'))
    if ($isUpdate) { Write-UpdateSeen $Target }      # before the new files go in: pack_version.json still names the old build
    if (-not $isUpdate) {
        # Saved before the first file is copied: once config.json is there, a setup run again is an "update", which asks
        # neither question and would install every part.
        try { Write-RelayParts $RelayPartsNow } catch { Warn ('Could not save the chosen parts in ' + (Get-RelayPartsFile) + '.') }
        $State.free = $(if ($fm.Choice -eq 'yes' -and $fm.Keys -gt 0) { @($script:FreeKeyNames) -join ',' } else { '' })
        Write-State $State
    }
    $srcRoot = (Get-Item -LiteralPath $source).FullName.TrimEnd('\')
    $copied = 0; $kept = 0
    # Whole files only: each is copied under a temporary name and then moved into place, so a copy cut off half way
    # leaves no half-written file. The activation policy goes first (no copy is ever without it) and pack_version.json
    # last (below, after the config upgrade), so an update cut off half way is never taken for a finished one.
    $files = @(Get-ChildItem -LiteralPath $source -Recurse -File -Force | Where-Object { $_.FullName.Substring($srcRoot.Length + 1) -ne 'pack_version.json' } |
        Sort-Object { $(if ($_.FullName.Substring($srcRoot.Length + 1) -eq 'activation_policy.json') { 0 } else { 1 }) })
    foreach ($f in $files) {
        $rel = $f.FullName.Substring($srcRoot.Length + 1)
        $dest = Join-Path $Target $rel
        if (($keepIfPresent -contains $rel) -and (Test-Path -LiteralPath $dest)) { $kept++; continue }
        New-Item -ItemType Directory -Force -Path (Split-Path $dest -Parent) | Out-Null
        Copy-Whole $f.FullName $dest
        $copied++
    }
    foreach ($name in 'relay_setup.py', 'Uninstall-Relay.ps1', 'Activate-Relay.cmd', 'Update-Relay.cmd', 'Check-Relay.cmd', 'Message Sharing.cmd', 'Check-Relay.ps1', 'Relay-Common.ps1', 'Relay-Parts.ps1', 'Chat-Tab-Instructions.txt', 'README.txt') {
        $p = Join-Path $Here $name
        if (Test-Path -LiteralPath $p) { Copy-Item -LiteralPath $p -Destination (Join-Path $Target $name) -Force }
    }
    # Plain ASCII as before when it can be (the .cmd files read it); UTF-16 when the path has other letters (the .vbs reads both).
    $pwFile = Join-Path $Target 'pythonw.path'
    if ($pythonw -cmatch '[^ -]') { Set-Content -LiteralPath $pwFile -Value $pythonw -Encoding Unicode }
    else { Set-Content -LiteralPath $pwFile -Value $pythonw -Encoding ASCII }
    # The helper files go along, so the Relay window can add the helpers later without this setup folder.
    $extrasSrc = Join-Path $Here 'Extras'
    if (Test-Path -LiteralPath $extrasSrc) {
        $extrasDest = Join-Path $Target 'Extras'
        if (Test-Path -LiteralPath $extrasDest) { Remove-Item -LiteralPath $extrasDest -Recurse -Force }
        Copy-Item -LiteralPath $extrasSrc -Destination $extrasDest -Recurse -Force
    }
    $script:FilesCopied = $true
    Now ("Copied $copied files" + $(if ($kept -gt 0) { " (kept your own settings in $kept file(s))" } else { '' }) + '. Your data folder is never touched.')
    if (-not $freshConfig) {
        # An update keeps your config.json: add the settings this version needs and yours lacks, change nothing else.
        $out = & $py.Exe -I $helper config-upgrade --config (Join-Path $Target 'config.json') --defaults (Join-Path $source 'config.json')
        $upgradeRc = $LASTEXITCODE
        foreach ($l in @($out)) { Say $l }
        if ($upgradeRc -ne 0) { Stop-Install 'Your config.json could not be updated, so I stopped before marking this update as done.' 'Fix or remove the problem named above, then run the update again.' }
    }
    if (-not (Set-PlanSwitch $py $script:PlanState)) {
        Warn 'Relay could not save that it should use your Claude plan. Open Check Relay to try again.'
        Add-Failed 'planswitch' 'Your Claude plan' 'the setting could not be saved.'
    }
    $share = $(if ($NoShare) { 'off' } else { 'keep' })
    if ($share -ne 'keep') {
        $out = & $py.Exe -I $helper config-init --config (Join-Path $Target 'config.json') --shared $share
        foreach ($l in @($out)) { Say $l }
    }
    # Free models, only when the person said yes and gave a working key: offload.reach "wide" in this copy's config.json (and
    # offload.privacy "open" on the owner's copy only), data\free_models.json on (the copy's own choice, kept by updates; the
    # provider names only, never a key), then `relay offload on`. Never stops the install.
    if ($fm.Choice -eq 'yes' -and $fm.Keys -gt 0) {
        try {
            $fmArgs = @('free-models-apply', '--relay', $Target)
            if ($isOwnerCopy) { $fmArgs += '--owner' }
            if (@($script:FreeKeyNames).Count -gt 0) { $fmArgs += @('--providers', (@($script:FreeKeyNames) -join ',')) }
            $out = & $py.Exe -I $helper @fmArgs
            $fmRc = $LASTEXITCODE
            foreach ($l in @($out)) { Say $l }
            if ($fmRc -ne 0) { Warn 'Free models could not be switched on. Open the Relay window and press the Free models button, or run the setup again.'; Add-Failed 'freemodels' 'Free models' 'could not be switched on.' }
            else { $State.free = ''; Say 'Done. Free models are on.' }
        } catch { Warn 'Free models could not be switched on. Open the Relay window and press the Free models button.'; Add-Failed 'freemodels' 'Free models' 'could not be switched on.' }
    } elseif ($fm.Choice -eq 'yes') {
        Say 'No working free key was given, so free models stay off. Add a key any time in the Relay window (Free models, Set it up).'
    }
    # Last of all: the stamp the updater compares. Only now does this copy count as the new version.
    $stamp = Join-Path $source 'pack_version.json'
    if (Test-Path -LiteralPath $stamp) { Copy-Whole $stamp (Join-Path $Target 'pack_version.json') }
    Write-State $State
    # The chosen parts are saved, so the next update keeps them. A part switched off with -Parts on an update goes now.
    if ($partsBefore) {
        foreach ($p in $RelayParts) {
            if ($partsBefore[$p.Id] -and -not $RelayPartsNow[$p.Id]) {
                Say ('Removing ' + $p.Name + ', which is not in -Parts:')
                if (-not (Invoke-RelayPart 'remove' $p.Id $py $false)) { Warn ('Not all of ' + $p.Name + ' was removed. See the lines above.') }
            }
        }
    }
    try { Write-RelayParts $RelayPartsNow; Say ('Parts: ' + (Format-RelayParts $RelayPartsNow) + '. Add or remove one any time in the Relay window.') }
    catch { Warn ('Could not save the chosen parts in ' + (Get-RelayPartsFile) + '.') }
    Result ("Relay's files are in $Target.")

    # ------------------------------------------------------------ 5. Shortcuts
    Step 'shortcuts' 'Relay starts with Windows, and you get "Relay" on the Desktop and in the Start menu (status, Pause or Start, Update) and "Check Relay" in the Start menu.'
    New-Item -ItemType Directory -Force -Path $StartupDir | Out-Null
    New-StartupShortcut (Join-Path $StartupDir 'Relay Server.lnk') 'server' 'Relay server (hidden)'
    if ($RelayPartsNow['desk']) {
        New-StartupShortcut (Join-Path $StartupDir 'Relay Desk Helper.lnk') 'desk' 'Relay desk helper (click only, hidden)'
        Now 'Created "Relay Server" and "Relay Desk Helper" in your Startup folder.'
        Say 'The Relay button in the Claude app only suggests. It never changes the model unless you click it.'
    } else { Now 'Created "Relay Server" in your Startup folder.' }
    if (Get-RelayLaunch 'watch') { New-StartupShortcut (Join-Path $StartupDir 'Relay Game Watch.lnk') 'watch' 'Relay game watcher (hidden)' }      # not in the pack: only where gamewatch.py is installed
    # the Startup shortcuts stay as the backup: a second copy stops at once (the server's port, the desk helper's and the
    # watcher's single-instance mutex)
    foreach ($spec in @(Get-RelayTaskSpecs)) {
        try { Register-RelayStartTask $spec.Name $spec.Role $spec.Description; Now ($spec.Label.Replace(' starts at sign-in', '') + ' now starts as soon as you sign in to Windows.') }
        catch { Warn ('Could not add the sign-in task "' + $spec.Name + '" (' + $_.Exception.Message + '). ' + $spec.Label.Replace(' starts at sign-in', '') + ' still starts from the Startup folder, a minute or two later.') }
    }
    # The Claude app and Relay start with Windows (startup_app.py, one script for both installers).
    # First install only, as on the Mac: an update never switches it back on for someone who switched it off.
    if (-not $isUpdate -and (Test-Path -LiteralPath (Join-Path $Target 'startup_app.py'))) {
        try { foreach ($l in @(& $py.Exe (Join-Path $Target 'relay.py') startup on)) { Say $l } }
        catch { Warn 'Could not set the Claude app to start with Windows. You can switch it on in the Claude app''s settings.' }
    }
    # One icon, "Relay", opens the window: status, Pause or Start, Update (no new PIN) and the setup checks.
    $desktopLinkMade = $false
    try {
        New-Item -ItemType Directory -Force -Path $DesktopDir | Out-Null
        New-RelayShortcut (Join-Path $DesktopDir 'Relay.lnk')
        $desktopLinkMade = $true
        Now 'Created "Relay" on your Desktop.'
        Say 'Open it to see how Relay is doing, to pause or start it, and to update it when an update is available.'
    } catch { Warn ('Could not make the "Relay" shortcut on your Desktop. Double-click ' + (Get-Inviter 'Update-Relay.cmd' 'Check-Relay.cmd') + ' in ' + $Target + ' instead.') }
    try {
        New-Item -ItemType Directory -Force -Path $StartMenuDir | Out-Null
        New-RelayShortcut (Join-Path $StartMenuDir 'Relay.lnk')
        Now 'Created "Relay" in your Start menu.'
    } catch { Warn ('Could not make the "Relay" shortcut in your Start menu. Double-click ' + (Get-Inviter 'Update-Relay.cmd' 'Check-Relay.cmd') + ' in ' + $Target + ' instead.') }
    # 13 Dec 2026: Windows keeps the old picture of a shortcut whose icon file keeps its name (an update replaced relay.ico and
    # the Desktop kept the old logo). app\Refresh-Icons.ps1 points the "Relay" shortcuts at a copy named by the icon's content
    # and tells Explorer. In a throwaway test run (a folder given for the shortcuts) it makes no call to Explorer. Never stops the install.
    try {
        $refresh = Join-Path $Target 'app\Refresh-Icons.ps1'
        if (Test-Path -LiteralPath $refresh) {
            $refreshArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $refresh, '-Target', $Target, '-DesktopDir', $DesktopDir, '-StartMenuDir', $StartMenuDir)
            if ($IsThrowaway) { $refreshArgs += '-NoNotify' }
            foreach ($l in @(& powershell.exe @refreshArgs)) { if ("$l".Trim()) { Say ("$l").Trim() } }
        }
    } catch { Warn 'Could not refresh the Relay icon. If the old logo still shows, restart Windows Explorer or sign out and in again.' }
    # The two older Desktop icons are replaced by "Relay": removed only once it exists, and only when they are Relay's own.
    if ($desktopLinkMade) {
        foreach ($old in 'Update Relay.lnk', 'Relay On Off.lnk') {
            $oldPath = Join-Path $DesktopDir $old
            try {
                if ((Test-Path -LiteralPath $oldPath) -and (Test-OwnShortcut $oldPath $Target)) {
                    Remove-Item -LiteralPath $oldPath -Force
                    Now ('Removed the old "' + $old.Replace('.lnk', '') + '" icon from your Desktop. "Relay" does the same.')
                }
            } catch { Warn ('Could not remove the old "' + $old.Replace('.lnk', '') + '" icon from your Desktop. You can delete it yourself.') }
        }
    }
    try {
        New-Item -ItemType Directory -Force -Path $StartMenuDir | Out-Null
        $lnk = Get-RelayLink (Join-Path $StartMenuDir 'Check Relay.lnk')
        $lnk.TargetPath = Join-Path $Target 'Check-Relay.cmd'
        $lnk.WorkingDirectory = $Target
        $lnk.Description = 'Check that Relay works and finish what is left'
        $ico = Join-Path $Target 'app\relay.ico'
        if (Test-Path -LiteralPath $ico) { $lnk.IconLocation = $ico }
        $lnk.Save()
        Now 'Created "Check Relay" in your Start menu.'
        Say 'It shows this list again any time and finishes what is left.'
    } catch { Warn ('Could not make the "Check Relay" shortcut in your Start menu. Double-click Check-Relay.cmd in ' + $Target + ' instead.') }
    Result 'shortcuts made.'

    # ------------------------------------------------------------ 6. Claude Code settings (the Claude Code part)
    if ($RelayPartsNow['code']) {
    Step 'settings' 'Connects Relay to Claude Code, so Relay can add a one-line note to each message. A copy of your old settings is kept.'
    if (Add-RelayCode $py) { Result 'Relay is in your Claude Code settings.' } else { Result 'not everything was added. See the lines above.' -Warn; Add-Failed 'mcp' 'Relay in Claude Code' 'not all of it was added. Close Claude completely, then open this setup file again.' }
    # Claude Code kept new enough for autoCompactWindow (2.1.288): `claude update` once per setup or Update Relay. It never stops the install.
    if ($MayInstall -and -not $FakeBin) {
        $ccUpdate = Join-Path $Target 'claude_code_update.py'
        if (Test-Path -LiteralPath $ccUpdate) {
            try { foreach ($l in @(& $py.Exe -I $ccUpdate)) { Now ([string]$l).Trim() } } catch { Warn 'Could not check the Claude Code version.' }
        }
    }
    }

    # ------------------------------------------------------------ 7 to 9. Agents, CLAUDE.md, skills (the helpers part)
    if ($RelayPartsNow['extras']) {
        Step 'agents' 'Four small helpers Claude can hand work to: two on Haiku, one on Sonnet, one on Opus.'
        if (Add-RelayAgents) { Result 'helper agents are in place.' } else { Result 'no helper agent was added.' -Warn; Add-Failed 'agents' 'Helper agents' 'not added.' }

        Step 'claudemd' 'Adds a short, clearly marked note to your CLAUDE.md file (Claude reads it in every chat). Your own text there is not touched.'
        if (Add-RelayClaudeMd $py) { Result 'CLAUDE.md is up to date.' } else { Result 'CLAUDE.md was not changed. See the lines above.' -Warn; Add-Failed 'claudemd' 'Relay''s rules in CLAUDE.md' 'not added.' }

        Step 'skills' 'Two small skills for Claude: one keeps project notes up to date, one tidies your pinned chats.'
        if (Add-RelaySkills) { Result 'skills are in place.' } else { Result 'no skill was added.' -Warn; Add-Failed 'skills' 'Skills' 'not added.' }
    }

    # ------------------------------------------------------------ 10. Tools and plugins
    Step 'tools' 'Lists the extra programs and plugins that are missing and asks once before installing them.'
    $toolsResult = ''
    if (-not $MayInstall) {
        Say 'Skipped: this is a test run (-ProfileDir is not your own user profile).'
        $toolsResult = 'skipped in a test run.'
    } else {
        if ($NoTools) { Say 'No tools are installed (-NoTools).' }
        if (-not $offerPlugins) { Say 'Plugins skipped (-NoPlugins).' }
        Update-ToolPath
        $allTools = @()
        $needMarkItDown = $false
        if (-not $NoTools) {
            $allTools = @($toolList | Where-Object { -not (Test-ToolReady $_) })
            $needMarkItDown = -not (Find-Tool 'markitdown')
        }
        $have = @()
        if ($offerPlugins) { $have = @(Get-PluginIds) }
        $allPlugins = @($(if ($offerPlugins) { $plugins | Where-Object { $have -notcontains $_.Install } }))
        $memHere = $have -contains $MemPlugin
        # the tier a claude-mem that is not there yet gets. An update never adds it.
        $pc = Get-PcSize
        $tier = Get-MemoryChoice $State
        if ($fromUpdater) { $tier = 'off' }
        if ($offerPlugins -and -not ($fromUpdater -or $memHere)) {
            $State.claudemem = $tier
            Say ('Memory (claude-mem, optional): ' + $tier + '. This PC has ' + $pc.Words + ', so ' + $pc.Best + ' fits best. To change it: -ClaudeMem Full, Light or Off.')
        }
        $offerMem = $SetupUi -and $offerPlugins -and -not $fromUpdater      # the window can always take a pick
        $missingTools = @(Select-Wanted $allTools ($memHere -or $tier -ne 'off'))
        $missingPlugins = @(Select-Wanted $allPlugins ($tier -ne 'off'))
        $missing = [bool]($missingTools.Count -or $needMarkItDown -or $missingPlugins.Count)
        $answer = $null
        if ($missing -or $offerMem) {
            $names = @($missingTools | ForEach-Object { $_.About })
            if ($needMarkItDown) { $names += 'MarkItDown (lets Claude read Word, PowerPoint, Excel and PDF files)' }
            $names += @($missingPlugins | ForEach-Object { $_.Label })
            if ($missing) {
                Say 'These are not on this PC yet:'
                foreach ($n in $names) { Say ('  - ' + $n) }
                if (@($missingPlugins | Where-Object { $_.Install -eq $MemPlugin }).Count) { Say 'claude-mem uses your own Claude usage to write its summaries.' }
                Say 'If Windows asks you to allow an install, click Yes.'
            }
            $answer = Read-InstallAnswer $names $offerMem
            if ($answer -match '\s+(full|light|off)\s*$') {
                $memPicked = $tier = $State.claudemem = $Matches[1].ToLowerInvariant()
                $answer = $answer -replace '\s+(full|light|off)\s*$', ''
                $missingTools = @(Select-Wanted $allTools ($memHere -or $tier -ne 'off'))
                $missingPlugins = @(Select-Wanted $allPlugins ($tier -ne 'off'))
                $missing = [bool]($missingTools.Count -or $needMarkItDown -or $missingPlugins.Count)
            }
        }
        if (-not $missing) {
            Say 'Nothing to install here.'
            $toolsResult = 'everything is already there.'
        } else {
            if ($null -eq $answer) {
                Say 'This window cannot ask questions, so nothing extra was installed.'
                Show-LaterCommands $missingTools $needMarkItDown $missingPlugins
                $toolsResult = 'nothing extra was installed (see the commands above).'
            } elseif ($answer -notmatch '^\s*(y|yes)?\s*$') {
                Say 'Skipped.'
                Show-LaterCommands $missingTools $needMarkItDown $missingPlugins
                $toolsResult = 'skipped on your answer (see the commands above).'
            } else {
                foreach ($t in $missingTools) { Install-Tool $t }
                if ($needMarkItDown) { Install-MarkItDown }
                # before claude-mem's first start, so Light never downloads the big search part
                if (@($missingPlugins | Where-Object { $_.Install -eq $MemPlugin }).Count) { Set-ClaudeMemChoices (Join-Path $ProfileDir '.claude-mem') $tier ([bool]$memPicked) }
                if ($missingPlugins.Count) { Install-Plugins $missingPlugins }
                $toolsResult = 'done. Anything that did not install is listed at the end.'
            }
        }
        if ($offerPlugins -and @(Get-PluginIds) -contains $MemPlugin) {
            # one that is already there keeps its tier unless the person picked one; it is never removed
            if ($memPicked -eq 'off') { Say ('claude-mem is on this PC and I do not remove it. To remove it: claude plugin uninstall ' + $MemPlugin) }
            else { Set-ClaudeMemChoices (Join-Path $ProfileDir '.claude-mem') $(if ($memPicked) { $memPicked } else { 'full' }) ([bool]($memPicked -and $memHere)) }
        }
    }
    Result $toolsResult

    # Admin mode (rule 288): the copy above wrote over some of the owner's extras, so they are put back. It says and does
    # nothing on anyone else's PC. updater.py does the same itself once this script is done (it holds the lock until then).
    if ((-not $fromUpdater) -and (Test-Path -LiteralPath (Join-Path $Target 'admin.py'))) {
        if ($script:UpdateLock) { $script:UpdateLock.Dispose() }      # every file is in place, and the refresh takes this lock itself
        try { foreach ($l in @(& $py.Exe -I (Join-Path $Target 'admin.py') refresh --data (Join-Path $Target 'data'))) { Say $l } }
        catch { Warn 'Could not refresh the admin files.' }
    }

    # ------------------------------------------------------------ 11. Start
    Step 'start' ('Starts Relay' + $(if ($RelayPartsNow['desk']) { ' and its button for the Claude app' }) + ' in the background (no window) and checks that it works.')
    if ($NoStart) {
        Say 'Skipped (-NoStart). It starts by itself the next time you sign in to Windows.'
        Result 'not started now.'
    } else {
        $port = Get-ServerPort
        Start-Hidden 'server'
        if ($RelayPartsNow['desk']) { Start-Hidden 'desk' }
        $wait = $(if ($FakeBin -and $env:RELAY_TEST_WAIT) { [int]$env:RELAY_TEST_WAIT } else { 15 })
        $script:ServerUp = Test-ServerUp $port $wait
        if ($script:ServerUp) { Result "The Relay server answers on port $port." }
        else {
            $late = "The server did not answer on port $port within $wait seconds. Sign out and in again, or open Check Relay from the Start menu and say Y."
            if ($script:PortNote) { $late = $script:PortNote }
            Warn $late
            Send-Result $late
        }
    }

    # ------------------------------------------------------------ 12 and 13. The two steps done by hand
    if ((-not $NoExtension) -and $RelayPartsNow['browser']) {
        Step 'extension' 'You load Relay''s extension into your browser once. I tell you each click and wait for you.'
        Invoke-ExtensionStep $script:ServerUp $StartedAt $State
        Write-State $State
        Result $(switch ($State.extension) { 'seen' { 'Relay saw the extension working.' } 'done' { 'you said it is done.' } default { 'left for later (NOT YET).' } })
    }
    if ((-not $NoExtension) -and ($RelayPartsNow['browser'] -or $RelayPartsNow['desk'])) {
        Step 'profile' 'You paste a short text into your Claude profile once, so the Chat tab and claude.ai use Relay''s advice. I copy it for you.'
        Invoke-ProfileStep $State
        Write-State $State
        Result $(switch ($State.profile) { 'seen' { 'Relay saw it in your Claude profile.' } 'done' { 'you said it is saved.' } default { 'left for later (NOT YET).' } })
    }

    # ------------------------------------------------------------ an update: does the browser run the new extension?
    # (4 Dec 2026) ext_version.py waits for the extension to reload itself and, when it did not, shows a message box
    # with the steps. It runs here because this installer is new even when the updater and the Relay window are old.
    if ($fromUpdater -and $script:Py -and (Test-Path -LiteralPath (Join-Path $Target 'ext_version.py'))) {
        try { foreach ($l in @(& $script:Py.Exe -I (Join-Path $Target 'ext_version.py') --after-update --target $Target)) { Say ([string]$l).Trim() } }
        catch { Warn 'Could not check the browser extension. If you use it, reload it once on brave://extensions.' }
    }

    $code = Show-Final $false ''
    # An open Relay window runs the code it was started with, so after an update it still showed the old version (29 Dec 2026).
    # It is ended here, not in the window or the updater, because this installer is new even when those two are old.
    try {
        $app = Get-RelayLaunch 'app'
        $open = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf(('-File "' + $app.Marker + '"'), [StringComparison]::OrdinalIgnoreCase) -ge 0 })
        if ($open) {
            $open | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -PassThru -ErrorAction SilentlyContinue } | Wait-Process -Timeout 10 -ErrorAction SilentlyContinue
            Start-Hidden 'app'
        }
    } catch { }      # the update itself is done: at worst the old window stays until it is closed
    exit $code
} catch {
    Write-Host ''
    Write-Host ('  The setup hit an error: ' + $_.Exception.Message) -ForegroundColor Red
    try { Write-Host ('  Where: ' + ([string]$_.InvocationInfo.ScriptName) + ' line ' + $_.InvocationInfo.ScriptLineNumber + ': ' + ([string]$_.InvocationInfo.Line).Trim()) -ForegroundColor Red } catch { }
    $script:ErrorWords = 'The setup hit an error: ' + $_.Exception.Message
    Restart-StoppedRelay
    try { $code = Show-Final $true 'the setup hit an error (see the line above).' }
    catch {
        # even the list failed: the window still gets its last line
        $code = 1
        Send-Final 1 ('Relay is NOT fully installed. ' + $script:ErrorWords) $script:ErrorWords
    }
    exit $code
}
