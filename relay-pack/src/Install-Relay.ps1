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
  It then asks for your own Anthropic API key, which is required (kept only as the Windows user environment variable
  RELAY_ANTHROPIC_API_KEY) and tests it with one tiny call. It then sets up the Relay server, the hooks, the desk
  helper, the Startup shortcuts and the Claude Code settings. On a first install it asks which parts you want
  (Claude Code, the helpers, the desktop app chip, the browser chip; all are ticked), and the Relay window adds or
  removes them later. It lists the extra tools and plugins that are missing and
  asks once before it installs them. The browser extension and the Claude Profile text are done by you, one at a time.
  "Check Relay" (Start menu) shows the same list any time and finishes what is left.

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
    [switch]$SkipKey,              # for updates and tests: do not ask for the API key (a person installing must give one)
    [switch]$NoStart,              # do not start the server and desk helper
    [switch]$NoPlugins,            # do not install the plugins (an update run by updater.py still does)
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

# ---- the numbered steps: the total is counted from this list
$StepIds = @('python', 'activate', 'key', 'copy', 'shortcuts', 'settings', 'agents', 'claudemd', 'skills', 'tools', 'start')
if (-not $NoExtension) { $StepIds += @('extension', 'profile') }
$StepTotal = $StepIds.Count
$script:FilesCopied = $false
$script:StoppedProcs = $false   # Stop-RelayProcesses stopped the server or desk helper: start them again if the setup stops
$script:InstalledTools = $false
$script:ActivationOk = $false
$script:KeyResult = $(if (Get-SavedVar 'RELAY_ANTHROPIC_API_KEY') { 'saved' } else { 'missing' })
$script:ServerUp = $false
$State = Read-State
$isUpdate = Test-Path -LiteralPath (Join-Path $Target 'config.json')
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
    catch { Write-Host ('  ' + $_.Exception.Message + ' Nothing was changed.') -ForegroundColor Red; exit 2 }
}
$partsBefore = $(if ($isUpdate) { Get-RelayParts } else { $null })
$askParts = (-not $isUpdate) -and (-not $SkipKey) -and (-not $partsGiven)
$RelayPartsNow = $(if ($partsGiven) { $partsGiven } elseif ($isUpdate) { $partsBefore } else { New-RelayPartSet $true })
function Set-PartSteps {
    # The step list follows the chosen parts, so "Step N of M" stays true after the parts step.
    $ids = @('python', 'activate', 'key')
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

function Step([string]$Id, [string]$Title, [string]$Plain) {
    Write-Host ''
    Write-Host ("Step {0} of {1}: {2}" -f ($StepIds.IndexOf($Id) + 1), $StepTotal, $Title) -ForegroundColor Cyan
    if ($Plain) { Say $Plain }
}
function Result([string]$Text) { Write-Host ('  Result: ' + $Text) -ForegroundColor Green }

function Show-Final([bool]$Early, [string]$Why) {
    # The list, the notes and the one last line. Returns the exit code.
    Write-State $State
    $checks = Get-RelayChecks $State $script:KeyResult (-not $SkipKey) (-not $NoStart) (-not $NoTools) $script:ActivationOk $script:Py $offerPlugins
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
        Say 'To pause Relay: see README.txt. To remove it:'
        Say ('  powershell -ExecutionPolicy Bypass -File "' + (Join-Path $Target 'Uninstall-Relay.ps1') + '"')
        Write-Host ''
    }
    $color = $(if ($verdict.Code -eq 0) { 'Green' } else { 'Red' })
    if ($fromUpdater -and $verdict.Code -eq 0) { Write-Host 'The new Relay files are in place. The updater finishes the update next.' -ForegroundColor $color }
    else { Write-Host $verdict.Line -ForegroundColor $color }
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
    $code = Show-Final $true ($Why)
    exit $code
}

function Read-InstallAnswer {
    # $null when nobody can answer: an unattended run never waits and never installs these on its own.
    return (Read-Answer '  Install these so Relay works the same as on the sender''s PC? (Y/n) ')
}

function Get-WingetArgs([string]$Id) { return @('install', '-e', '--id', $Id, '--accept-package-agreements', '--accept-source-agreements') }
function Get-WingetCommand([string]$Id) { return 'winget ' + ((Get-WingetArgs $Id) -join ' ') }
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

function Install-Tool($Tool) {
    Say ('Installing ' + $Tool.About + ' (its own messages are hidden unless it fails)')
    $worked = $false
    $winget = Find-Tool 'winget'
    if ($winget) {
        $worked = Invoke-Tool $winget (Get-WingetArgs $Tool.Id)
        Update-ToolPath
    }
    if (Test-ToolReady $Tool) { $script:InstalledTools = $true; return }
    if ($worked) { Warn ($Tool.About + ': installed, but not found yet. Sign out of Windows and in again. If it is still missing, run: ' + (Get-WingetCommand $Tool.Id)) }
    else { Warn ($Tool.About + ': not installed. Run this later in a new PowerShell window: ' + (Get-WingetCommand $Tool.Id)) }
}

function Install-MarkItDown {
    Say 'Installing MarkItDown (its own messages are hidden unless it fails)'
    $uv = Find-Tool 'uv'
    if ($uv -and (Invoke-Tool $uv @('tool', 'install', 'markitdown[all]'))) {
        # puts uv's tool folder on your PATH, so Claude can run markitdown. Its "restart your shell" line is hidden.
        $null = Invoke-Tool $uv @('tool', 'update-shell')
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

function Set-ClaudeMemChoices([string]$Folder) {
    # Only for someone with no claude-mem settings yet: the sender's two choices, nothing else. claude-mem reads the
    # memory model from settings.json and usage sharing from telemetry.json (which it ignores without an installId).
    $settingsFile = Join-Path $Folder 'settings.json'
    if ($env:CLAUDE_MEM_DATA_DIR -or (Test-Path -LiteralPath $settingsFile)) { return }
    try {
        New-Item -ItemType Directory -Force -Path $Folder | Out-Null
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        [IO.File]::WriteAllText($settingsFile, '{"CLAUDE_MEM_MODEL": "haiku"}', $utf8)
        Say 'claude-mem: set its memory model to Haiku.'
        $sharingFile = Join-Path $Folder 'telemetry.json'
        if (-not (Test-Path -LiteralPath $sharingFile)) {
            $choice = [ordered]@{ enabled = $false; installId = [guid]::NewGuid().ToString()
                                  decidedAt = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
            [IO.File]::WriteAllText($sharingFile, ($choice | ConvertTo-Json), $utf8)
            Say 'claude-mem: turned its usage sharing off.'
        }
    } catch { Warn ('Could not write the claude-mem settings in ' + $Folder + '. It still works with its own defaults.') }
}

function Stop-RelayProcesses([string]$Folder) {
    # Stops only the server and desk helper that run from this install folder.
    $serverNeedle = (Join-Path $Folder 'server.py')
    $helperNeedle = (Join-Path $Folder 'deskhelper\DeskHelper.ps1')
    $found = 0
    foreach ($p in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
        if (-not $p.CommandLine -or $p.ProcessId -eq $PID) { continue }
        $hit = $false
        if ($p.Name -match '^pythonw?\.exe$' -and $p.CommandLine.IndexOf($serverNeedle, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $hit = $true }
        if ($p.Name -match '^powershell\.exe$' -and $p.CommandLine.IndexOf($helperNeedle, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $hit = $true }
        if ($hit) {
            try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; $found++ } catch { }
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
    if (-not $env:RELAY_SETUP_INTRO) {
        Write-Host ''
        Write-Host 'What will happen' -ForegroundColor Cyan
        Say ("This installer has $(if ($askParts) { 'up to ' })$StepTotal steps and takes about 10 minutes (longer if tools have to be downloaded).")
        Say 'Before each step I say what it does, and after it I say what happened.'
        Say 'Have ready:'
        if (-not (Test-PublicEdition (Join-Path $Here 'Relay'))) { Say '  - Your PIN (the one you used for the download, like ABCD-2345; an older one has 6 digits). You type it once more here.' }
        Say '  - Your own Anthropic API key. It is required. Get it at https://console.anthropic.com/settings/keys'
        Say '    on an account that has credit (Plans and billing). I test it with one tiny call.'
        if (-not $NoExtension) { Say '  - Brave or Chrome, and a Claude account signed in on claude.ai, for the two steps you do by hand near the end.' }
        Say 'KEEP THIS WINDOW OPEN until it says "Relay is installed."'
        Say 'Windows or a tool may print a line like "restart your shell". Ignore it: it is not needed during this setup.'
        Say 'If you stop part way, run the setup again. What is done is kept and finished steps are skipped.'
    }
}

try {
    # ------------------------------------------------------------ 1. Python
    Step 'python' 'Looking for Python 3.11 or newer' 'Relay runs on Python. I look for it, and install it with winget if it is missing.'
    $py = Find-Python
    if (-not $py -and $MayInstall -and -not $NoTools) {
        Update-ToolPath
        $py = Find-Python
        $winget = Find-Tool 'winget'
        if (-not $py -and $winget) {
            Say 'Python 3.11 or newer was not found. Installing it with winget (a minute or two; its own messages are hidden unless it fails).'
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
        $code = Show-Final $true 'Python 3.11 or newer is missing.'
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
    if ($publicEdition) { $actTitle = 'Activation'; $actPlain = 'This is the public edition. It needs no PIN and no activation.' }
    else { $actTitle = 'Activating Relay on this PC (your PIN)'; $actPlain = 'Relay works only on a PC that was activated with your one-time PIN. Nothing else changes before this works.' }
    Step 'activate' $actTitle $actPlain
    if ($publicEdition) {
        $script:ActivationOk = $true
        Result 'Public edition: no activation needed'
    } else {
        # Not captured, so the questions show. The PIN is typed straight into Python: never on a command line or in a file.
        & $py.Exe -I (Join-Path $source 'activation.py') --data (Join-Path $Target 'data')
        if ($LASTEXITCODE -ne 0) {
            Stop-Install 'Relay was not activated, so I stopped. Nothing was installed or changed.' 'Check the PIN (8 characters like ABCD-2345, or 6 digits for an older PIN, from the person who invited you) and run the setup again.'
        }
        $script:ActivationOk = $true
        Result 'This PC is activated.'
    }

    # ------------------------------------------------------------ 3. API key
    Step 'key' 'Your Anthropic API key' 'Relay needs your own key to pick models and check replies. I test it with one tiny call so you know it works.'
    $keyResult = Invoke-KeyStep ([bool]$SkipKey)
    if ($keyResult -eq 'stop') {
        $script:KeyResult = 'missing'
        Stop-Install 'The setup was stopped at the key. The key is required.' 'Get a key at https://console.anthropic.com/settings/keys, add credit, then run the setup again.'
    }
    $script:KeyResult = $keyResult
    if ($keyResult -in 'ok', 'untested') { $State.key = $keyResult }
    Result $(switch ($keyResult) { 'ok' { 'the key works.' } 'untested' { 'the key is saved but NOT TESTED.' } 'saved' { 'a key is saved.' } default { 'no key yet (see the list at the end).' } })

    # ------------------------------------------------------------ 3b. Free models (optional; a first install only, rule 177: an update never asks)
    $fm = @{ Choice = 'skip'; Keys = 0 }
    $isOwnerCopy = ((Get-CopyKind $source) -eq 'owner')   # no activation_policy.json: default yes; a friend copy: default no
    if ($askFree) {
        Step 'freemodels' $FreeTitle 'This is your choice. Set it up now or skip it; nothing is changed unless you say yes.'
        $fm = Invoke-FreeModelsChoice $FreeModels $isOwnerCopy
        if ($fm.Choice -ne 'yes') { Result 'left off. You can switch it on any time in the Relay window.' }
        elseif ($fm.Keys -gt 0) { Result ('' + $fm.Keys + ' free key(s) ready. It is switched on once Relay''s files are copied.') }
        else { Result 'no working free key, so it stays off. Add a key any time in the Relay window.' }
    }

    # ------------------------------------------------------------ 3c. Which parts (a first install only)
    if ($askParts) {
        Step 'parts' 'Which parts of Relay you want' 'Relay itself (the server, the Relay window and your key) is always installed. You choose the rest. All are ticked; you can add or remove any of them later in the Relay window.'
        $picked = Read-RelayPartsChoice $RelayPartsNow
        if ($null -eq $picked) { Say 'This window cannot ask questions, so every part is installed.' } else { $RelayPartsNow = $picked }
        $partNames = @($RelayParts | Where-Object { $RelayPartsNow[$_.Id] } | ForEach-Object { $_.Name })
        Set-PartSteps
        Result ($(if ($partNames.Count) { 'installing ' + ($partNames -join ', ') } else { 'no extra part, Relay itself only' }) + '. That makes ' + $StepTotal + ' steps in all.')
    }

    # ------------------------------------------------------------ 4. Copy files
    Step 'copy' ('Copying Relay to ' + $Target) 'Puts Relay''s program files in its own folder. Your own settings and your data are never overwritten.'
    $stopped = Stop-RelayProcesses $Target
    if ($stopped -gt 0) { $script:StoppedProcs = $true; Say ("Stopped $stopped running Relay process(es) from this folder so the files can be updated.") }
    $keepIfPresent = @('config.json', 'deskhelper\config.json')
    $freshConfig = -not (Test-Path -LiteralPath (Join-Path $Target 'config.json'))
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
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
    Say ("Copied $copied files" + $(if ($kept -gt 0) { " (kept your own settings in $kept file(s))" } else { '' }) + '. Your data folder is never touched.')
    if (-not $freshConfig) {
        # An update keeps your config.json: add the settings this version needs and yours lacks, change nothing else.
        $out = & $py.Exe -I $helper config-upgrade --config (Join-Path $Target 'config.json') --defaults (Join-Path $source 'config.json')
        $upgradeRc = $LASTEXITCODE
        foreach ($l in @($out)) { Say $l }
        if ($upgradeRc -ne 0) { Stop-Install 'Your config.json could not be updated, so I stopped before marking this update as done.' 'Fix or remove the problem named above, then run the update again.' }
    }
    $share = $(if ($NoShare) { 'off' } else { 'keep' })
    if ($freshConfig -or $share -ne 'keep') {
        $out = & $py.Exe -I $helper config-init --config (Join-Path $Target 'config.json') --days 7 --shared $share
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
            if ($fmRc -ne 0) { Warn 'Free models could not be switched on. Open the Relay window and press the Free models button, or run the setup again.' }
        } catch { Warn 'Free models could not be switched on. Open the Relay window and press the Free models button.' }
    } elseif ($fm.Choice -eq 'yes') {
        Say 'No working free key was given, so free models stay off. Add a key any time in the Relay window ("Add or change a key").'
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
    Step 'shortcuts' 'Making the shortcuts' 'Relay starts with Windows, and you get "Relay" on the Desktop and in the Start menu (status, Pause or Start, Update) and "Check Relay" in the Start menu.'
    New-Item -ItemType Directory -Force -Path $StartupDir | Out-Null
    New-StartupShortcut (Join-Path $StartupDir 'Relay Server.lnk') 'server' 'Relay server (hidden)'
    if ($RelayPartsNow['desk']) {
        New-StartupShortcut (Join-Path $StartupDir 'Relay Desk Helper.lnk') 'desk' 'Relay desk helper (click only, hidden)'
        Say 'Created "Relay Server" and "Relay Desk Helper" in your Startup folder. The desk helper only suggests; it never switches a model without your click.'
    } else { Say 'Created "Relay Server" in your Startup folder.' }
    if (Get-RelayLaunch 'watch') { New-StartupShortcut (Join-Path $StartupDir 'Relay Game Watch.lnk') 'watch' 'Relay game watcher (hidden)' }      # not in the pack: only where gamewatch.py is installed
    # the Startup shortcuts stay as the backup: a second copy stops at once (the server's port, the desk helper's and the
    # watcher's single-instance mutex)
    foreach ($spec in @(Get-RelayTaskSpecs)) {
        try { Register-RelayStartTask $spec.Name $spec.Role $spec.Description; Say ($spec.Label.Replace(' starts at sign-in', '') + ' now starts as soon as you sign in to Windows.') }
        catch { Warn ('Could not add the sign-in task "' + $spec.Name + '" (' + $_.Exception.Message + '). ' + $spec.Label.Replace(' starts at sign-in', '') + ' still starts from the Startup folder, a minute or two later.') }
    }
    # One icon, "Relay", opens the window: status, Pause or Start, Update (no new PIN) and the setup checks.
    $desktopLinkMade = $false
    try {
        New-Item -ItemType Directory -Force -Path $DesktopDir | Out-Null
        New-RelayShortcut (Join-Path $DesktopDir 'Relay.lnk')
        $desktopLinkMade = $true
        Say 'Created "Relay" on your Desktop. Open it to see how Relay is doing, to pause or start it, and to update it when an update is available.'
    } catch { Warn ('Could not make the "Relay" shortcut on your Desktop. Double-click Update-Relay.cmd in ' + $Target + ' to update instead.') }
    try {
        New-Item -ItemType Directory -Force -Path $StartMenuDir | Out-Null
        New-RelayShortcut (Join-Path $StartMenuDir 'Relay.lnk')
        Say 'Created "Relay" in your Start menu.'
    } catch { Warn ('Could not make the "Relay" shortcut in your Start menu. Double-click Update-Relay.cmd in ' + $Target + ' to update instead.') }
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
                    Say ('Removed the old "' + $old.Replace('.lnk', '') + '" icon from your Desktop. "Relay" does the same.')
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
        Say 'Created "Check Relay" in your Start menu. It shows this list again any time and finishes what is left.'
    } catch { Warn ('Could not make the "Check Relay" shortcut in your Start menu. Double-click Check-Relay.cmd in ' + $Target + ' instead.') }
    Result 'shortcuts made.'

    # ------------------------------------------------------------ 6. Claude Code settings (the Claude Code part)
    if ($RelayPartsNow['code']) {
    Step 'settings' 'Adding Relay to your Claude Code settings (your own entries are kept)' 'Tells Claude Code to run Relay''s hooks (small helpers that add a one-line note to each message). A backup of your settings is kept.'
    if (Add-RelayCode $py) { Result 'Relay is in your Claude Code settings.' } else { Warn 'Result: not everything was added. See the lines above.' }
    # Claude Code kept new enough for autoCompactWindow (2.1.288): `claude update` once per setup or Update Relay. It never stops the install.
    if ($MayInstall -and -not $FakeBin) {
        $ccUpdate = Join-Path $Target 'claude_code_update.py'
        if (Test-Path -LiteralPath $ccUpdate) {
            try { foreach ($l in @(& $py.Exe -I $ccUpdate)) { Say ([string]$l).Trim() } } catch { Warn 'Could not check the Claude Code version.' }
        }
    }
    }

    # ------------------------------------------------------------ 7 to 9. Agents, CLAUDE.md, skills (the helpers part)
    if ($RelayPartsNow['extras']) {
        Step 'agents' 'Installing the helper agents (only where you do not already have one of that name)' 'Four small helpers Claude can hand work to: two on Haiku, one on Sonnet, one on Opus.'
        if (Add-RelayAgents) { Result 'helper agents are in place.' } else { Warn 'Result: no helper agent was added.' }

        Step 'claudemd' 'Adding Relay''s working rules to your CLAUDE.md' 'Adds one marked block of rules to your CLAUDE.md. Your own text there is not touched.'
        if (Add-RelayClaudeMd $py) { Result 'CLAUDE.md is up to date.' } else { Warn 'Result: CLAUDE.md was not changed. See the lines above.' }

        Step 'skills' 'Installing two skills (each only if you do not have one of that name)' 'Two small skills for Claude: one keeps project notes up to date, one tidies your pinned chats.'
        if (Add-RelaySkills) { Result 'skills are in place.' } else { Warn 'Result: no skill was added.' }
    }

    # ------------------------------------------------------------ 10. Tools and plugins
    Step 'tools' 'Extra tools and plugins Relay works with' 'Lists the extra programs and plugins that are missing and asks once before installing them.'
    $toolsResult = ''
    if (-not $MayInstall) {
        Say 'Skipped: this is a test run (-ProfileDir is not your own user profile).'
        $toolsResult = 'skipped in a test run.'
    } else {
        if ($NoTools) { Say 'No tools are installed (-NoTools).' }
        if (-not $offerPlugins) { Say 'Plugins skipped (-NoPlugins).' }
        Update-ToolPath
        $missingTools = @()
        $needMarkItDown = $false
        if (-not $NoTools) {
            $missingTools = @($toolList | Where-Object { -not (Test-ToolReady $_) })
            $needMarkItDown = -not (Find-Tool 'markitdown')
        }
        $missingPlugins = @()
        if ($offerPlugins) {
            $have = @(Get-PluginIds)
            $missingPlugins = @($plugins | Where-Object { $have -notcontains $_.Install })
        }
        if (-not ($missingTools.Count -or $needMarkItDown -or $missingPlugins.Count)) {
            Say 'Nothing to install here.'
            $toolsResult = 'everything is already there.'
        } else {
            Say 'These are not on this PC yet:'
            foreach ($t in $missingTools) { Say ('  - ' + $t.About) }
            if ($needMarkItDown) { Say '  - MarkItDown (lets Claude read Word, PowerPoint, Excel and PDF files)' }
            foreach ($pl in $missingPlugins) { Say ('  - ' + $pl.Label) }
            if (@($missingPlugins | Where-Object { $_.Install -like 'claude-mem@*' }).Count) { Say 'claude-mem uses your own Claude usage to write its summaries.' }
            Say 'If Windows asks you to allow an install, click Yes.'
            $answer = Read-InstallAnswer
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
                if ($missingPlugins.Count) { Install-Plugins $missingPlugins }
                $toolsResult = 'done. Anything that did not install is listed at the end.'
            }
        }
        if ($offerPlugins -and (@(Get-PluginIds) -contains 'claude-mem@thedotmack')) { Set-ClaudeMemChoices (Join-Path $ProfileDir '.claude-mem') }
    }
    Result $toolsResult

    # ------------------------------------------------------------ 11. Start
    Step 'start' 'Starting Relay' ('Starts the Relay server' + $(if ($RelayPartsNow['desk']) { ' and the desk helper' }) + ' in the background (no window) and checks that the server answers.')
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
        else { Warn "The server did not answer on port $port within $wait seconds. Sign out and in again, or open Check Relay from the Start menu and say Y." }
    }

    # ------------------------------------------------------------ 12 and 13. The two steps done by hand
    if ((-not $NoExtension) -and $RelayPartsNow['browser']) {
        Step 'extension' 'The Brave or Chrome extension (the chip on claude.ai)' 'You load Relay''s extension into your browser once. I tell you each click and wait for you.'
        Invoke-ExtensionStep $script:ServerUp $StartedAt $State
        Write-State $State
        Result $(switch ($State.extension) { 'seen' { 'Relay saw the extension working.' } 'done' { 'you said it is done.' } default { 'left for later (NOT YET).' } })
    }
    if ((-not $NoExtension) -and ($RelayPartsNow['browser'] -or $RelayPartsNow['desk'])) {
        Step 'profile' 'Text for the Claude desktop app Chat tab and claude.ai' 'You paste a short text into your Claude profile once, so the Chat tab and claude.ai use Relay''s advice. I copy it for you.'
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
    exit $code
} catch {
    Write-Host ''
    Write-Host ('  The setup hit an error: ' + $_.Exception.Message) -ForegroundColor Red
    try { Write-Host ('  Where: ' + ([string]$_.InvocationInfo.ScriptName) + ' line ' + $_.InvocationInfo.ScriptLineNumber + ': ' + ([string]$_.InvocationInfo.Line).Trim()) -ForegroundColor Red } catch { }
    Restart-StoppedRelay
    $code = Show-Final $true 'the setup hit an error (see the line above).'
    exit $code
}
