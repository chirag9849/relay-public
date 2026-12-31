<#
.SYNOPSIS
  Removes what Install-Relay.ps1 added. Safe to run again.

.DESCRIPTION
      powershell -ExecutionPolicy Bypass -File .\Uninstall-Relay.ps1
  Stops every process that runs from the install folder, removes the two Startup shortcuts,
  removes only the three Relay hook entries, the Code tab add-on's folder in CLAUDE_CODE_PLUGIN_DIRS, the env values
  Relay set that you have not changed, the "relay" tools entry in .claude.json (only if it points at this install) and
  the Relay block in CLAUDE.md and the agents and skills Relay added (only while they are still Relay's copy), asks before removing Relay's API key (RELAY_ANTHROPIC_API_KEY; ANTHROPIC_API_KEY is
  never removed) and the free-model keys it saved (GROQ_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY), and deletes the install folder (not when settings.json could not be changed, so no hook is left
  pointing at a missing file). Every part goes: Claude Code, the helpers, the desktop app chip; the browser chip is
  removed in the browser (it prints how). Your autoCompactWindow, plugins and any agent or skill you changed stay (it
  prints how to remove them).
#>
[CmdletBinding()]
param(
    [string]$Target = '',
    [string]$ProfileDir = '',
    [string]$StartupDir = '',
    [string]$DesktopDir = '',
    [string]$StartMenuDir = '',
    [string]$PythonExe = '',
    [switch]$KeepKey,              # do not ask about Relay's API key, keep it
    [switch]$RemoveKey,            # do not ask, remove Relay's API key (RELAY_ANTHROPIC_API_KEY)
    [string]$TaskName = '',        # the sign-in task that starts the server (default: "Relay Server"; none in a throwaway run)
    [string]$DeskTaskName = '',    # the one that starts the desk helper (default: "Relay Desk Helper"; none in a throwaway run)
    [string]$WatchTaskName = ''    # the one that starts the game watcher (default: "Relay Game Watch"; none in a throwaway run)
)

$ErrorActionPreference = 'Stop'
if (-not $Target)     { $Target = Join-Path $env:LOCALAPPDATA 'Relay' }
if (-not $ProfileDir) { $ProfileDir = $env:USERPROFILE }
if (-not $StartupDir) { $StartupDir = [Environment]::GetFolderPath('Startup') }
if (-not $DesktopDir) { $DesktopDir = [Environment]::GetFolderPath('Desktop') }
$Target = [IO.Path]::GetFullPath($Target)
# A console whose current folder is the Relay folder would keep it from being deleted: step out first.
if (([Environment]::CurrentDirectory.TrimEnd('\') + '\').StartsWith($Target.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
    Set-Location -LiteralPath ([IO.Path]::GetTempPath()); [Environment]::CurrentDirectory = [IO.Path]::GetTempPath()
}
if (-not $StartMenuDir) {
    # a throwaway profile never reaches the real Start menu
    $isOwnProfile = [IO.Path]::GetFullPath($ProfileDir).TrimEnd('\') -eq [IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\')
    $StartMenuDir = $(if ($isOwnProfile) { [Environment]::GetFolderPath('Programs') } else { Join-Path $ProfileDir 'StartMenu\Programs' })
}
$isOwn = [IO.Path]::GetFullPath($ProfileDir).TrimEnd('\') -eq [IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\')
if (-not $TaskName -and $isOwn) { $TaskName = 'Relay Server' }
if (-not $DeskTaskName -and $isOwn) { $DeskTaskName = 'Relay Desk Helper' }
if (-not $WatchTaskName -and $isOwn) { $WatchTaskName = 'Relay Game Watch' }
$ClaudeDir = Join-Path $ProfileDir '.claude'
$Here = $PSScriptRoot
$script:StepNo = 0
$script:Removed = @()          # the plain list printed at the end

function Step([string]$text) { $script:StepNo++; Write-Host ''; Write-Host ("Step {0}: {1}" -f $script:StepNo, $text) -ForegroundColor Cyan }
function Say([string]$text)  { Write-Host ('  ' + $text) }
function Warn([string]$text) { Write-Host ('  NOTE: ' + $text) -ForegroundColor Yellow }

function Find-Python {
    $tries = @()
    if ($PythonExe) { $tries += ,@($PythonExe) }
    $tries += ,@('py', '-3')
    $tries += ,@('python')
    foreach ($t in $tries) {
        try {
            $exe = $t[0]
            $pre = @(); if ($t.Count -gt 1) { $pre = $t[1..($t.Count - 1)] }
            $oldEnc = $null; $oldIo = $env:PYTHONIOENCODING
            try { $oldEnc = [Console]::OutputEncoding; [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { $oldEnc = $null }
            $env:PYTHONIOENCODING = 'utf-8'
            try { $out = & $exe @pre -c "import sys; print(sys.version_info[0]*100+sys.version_info[1]); print(sys.executable)" 2>$null }
            finally {
                $env:PYTHONIOENCODING = $oldIo
                if ($oldEnc) { try { [Console]::OutputEncoding = $oldEnc } catch { } }
            }
            if ($LASTEXITCODE -ne 0 -or -not $out) { continue }
            $lines = @($out)
            if ([int]$lines[0] -ge 308 -and (Test-Path -LiteralPath $lines[1])) { return @{ Exe = [string]$lines[1] } }
        } catch { }
    }
    return $null
}

function Stop-RelayProcesses([string]$Folder) {
    # Every process that runs from the install folder: its program or its command line names a file in it (the server,
    # the desk helper, the MCP server Claude Code started, an activation check, a hook). This uninstaller and the
    # windows that started it (Uninstall-Relay.cmd lives in the same folder) are left running.
    $needle = $Folder.TrimEnd('\') + '\'
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
    $mine = @{}          # keyed by the id as text: $PID is an Int32, the CIM ids are UInt32
    $id = [string]$PID
    while ($id -and $id -ne '0' -and -not $mine.ContainsKey($id)) {
        $mine[$id] = $true
        $parent = @($all | Where-Object { [string]$_.ProcessId -eq $id })
        $id = if ($parent.Count -gt 0) { [string]$parent[0].ParentProcessId } else { '' }
    }
    # The server goes before the hidden Claude Code it runs (its command line names mod\relay-plan in this folder), so
    # that is not started again. Waits until they are gone, up to 10 s. No other claude process matches.
    $found = @{}
    $until = (Get-Date).AddSeconds(10)
    do {
        $hits = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            -not $mine.ContainsKey([string]$_.ProcessId) -and
            (($_.CommandLine -and $_.CommandLine.IndexOf($needle, [StringComparison]::OrdinalIgnoreCase) -ge 0) -or
             ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($needle, [StringComparison]::OrdinalIgnoreCase))) })
        if (-not $hits.Count) { break }
        # Their Python children too: through a folder link a child names the real path, not this folder.
        $kids = @(foreach ($h in $hits) { Get-CimInstance Win32_Process -Filter ('ParentProcessId=' + $h.ProcessId) -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match '^pythonw?\.exe$' -and $_.CreationDate -ge $h.CreationDate -and -not $mine.ContainsKey([string]$_.ProcessId) } })
        $hits += $kids
        foreach ($p in @($hits | Sort-Object { [int]($_.CommandLine -like '*relay-plan*') })) {
            try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; $found[[string]$p.ProcessId] = $true } catch { }
        }
        Start-Sleep -Milliseconds 300
    } while ((Get-Date) -lt $until)
    return $found.Count
}

# Shortcuts are written and read through the Unicode shell interface (Relay\app\ShellLink.ps1, 14 Dec 2026): the
# pack keeps it in Relay\app, an installed copy in app. Without it Get-RelayLink falls back to WScript.Shell.
foreach ($slp in (Join-Path $Here 'app\ShellLink.ps1'), (Join-Path $Here 'Relay\app\ShellLink.ps1')) {
    if (Test-Path -LiteralPath $slp) { . $slp; break }
}
if (-not (Get-Command Get-RelayLink -ErrorAction SilentlyContinue)) {
    function Get-RelayLink([string]$Path) { return (New-Object -ComObject WScript.Shell).CreateShortcut($Path) }
}

function Test-OwnShortcut([string]$Path, [string]$Folder) {
    # True when the shortcut is Relay's own: its target or its arguments point into the install folder.
    try {
        $l = Get-RelayLink $Path
        $needle = $Folder.TrimEnd('\') + '\'
        foreach ($t in @($l.TargetPath, $l.Arguments)) {
            if ($t -and $t.IndexOf($needle, [StringComparison]::OrdinalIgnoreCase) -ge 0) { return $true }
        }
    } catch { }
    return $false
}

# ---- the API key
# Only RELAY_ANTHROPIC_API_KEY is Relay's own. ANTHROPIC_API_KEY is never removed: older setups saved Relay's key
# under it without noting whether it was already there, and other tools may use it.
# A test run or a throwaway profile never reads or writes the real user variables (the guard of Relay-Common.ps1).
function Get-SavedVar([string]$Name) { return [Environment]::GetEnvironmentVariable($Name, $(if ($env:RELAY_TEST_FAKE_BIN -or -not $isOwn) { 'Process' } else { 'User' })) }
function Set-UserVar([string]$Name, $Value) { [Environment]::SetEnvironmentVariable($Name, $Value, $(if ($env:RELAY_TEST_FAKE_BIN -or -not $isOwn) { 'Process' } else { 'User' })) }

function Invoke-UninstallKeyStep([bool]$Keep, [bool]$Remove) {
    if (-not (Get-SavedVar 'RELAY_ANTHROPIC_API_KEY')) { Say 'No RELAY_ANTHROPIC_API_KEY is saved.' }
    elseif ($Keep) { Say 'Kept RELAY_ANTHROPIC_API_KEY (-KeepKey).' }
    else {
        $yes = $Remove
        if (-not $yes) { $yes = (Read-Host -Prompt "  Also remove Relay's key (RELAY_ANTHROPIC_API_KEY) from this PC? (Y/N)") -match '^[Yy]' }
        if ($yes) { Set-UserVar 'RELAY_ANTHROPIC_API_KEY' $null; Say 'Removed RELAY_ANTHROPIC_API_KEY.' } else { Say 'Kept.' }
    }
    if (Get-SavedVar 'ANTHROPIC_API_KEY') {
        Say 'ANTHROPIC_API_KEY was left as it is, because other tools may use it. Relay does not use it. An older Relay'
        Say 'setup saved its key under that name. If you added it only for Relay, delete it in "Edit environment variables'
        Say 'for your account"; Claude Code in a terminal or VS Code reads it and can bill that key instead of your Claude subscription.'
    }
}

# The free-model keys Relay saved: Groq now; Gemini and OpenRouter from before 28 Dec 2026, so they are still listed
# and can still be removed. They are Relay's: -KeepKey keeps them, -RemoveKey removes them without asking.
$FreeKeyVars = @('GROQ_API_KEY', 'GEMINI_API_KEY', 'OPENROUTER_API_KEY')
function Invoke-UninstallFreeKeys([bool]$Keep, [bool]$Remove) {
    $present = @($FreeKeyVars | Where-Object { Get-SavedVar $_ })
    if ($present.Count -eq 0) { Say 'No free-model key is saved (GROQ_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY).'; return }
    if ($Keep) { Say ('Kept ' + ($present -join ', ') + ' (-KeepKey).'); return }
    $yes = $Remove
    if (-not $yes) { $yes = (Read-Host -Prompt ('  Also remove the free-model keys Relay saved (' + ($present -join ', ') + ') from this PC? (Y/N)')) -match '^[Yy]' }
    if ($yes) { foreach ($v in $present) { Set-UserVar $v $null; Say ('Removed ' + $v + '.') } } else { Say 'Kept.' }
}

# The two keys a "new version" notification registers for this user (update_notice.py), and nothing else there.
function Invoke-UninstallNoticeKeys([bool]$Ours) {
    if (-not $Ours) { return }      # a throwaway run or a folder that is not Relay's never touches the registry
    foreach ($k in 'HKCU:\Software\Classes\AppUserModelId\Relay.App', 'HKCU:\Software\Classes\relay-window') {
        if (Test-Path -LiteralPath $k) { Remove-Item -LiteralPath $k -Recurse -Force; Say ('Removed ' + $k) }
    }
}

Write-Host ''
Write-Host 'Relay uninstaller' -ForegroundColor Green
Write-Host ('Removing Relay from: ' + $Target)

# A safety check so a wrong -Target can never delete an unrelated folder.
$isRelay = (Test-Path -LiteralPath (Join-Path $Target 'server.py')) -and (Test-Path -LiteralPath (Join-Path $Target 'hooks\route_hook.py'))

if ($isRelay -and (Test-Path -LiteralPath (Join-Path $Target 'startup_app.py'))) {   # takes back only what "startup on" added
    $startPy = Find-Python
    if ($startPy) { try { foreach ($l in @(& $startPy.Exe (Join-Path $Target 'relay.py') startup off)) { Say $l } } catch { } }
}
Step 'Closing Relay and everything it started'
$tray = Join-Path $Target 'tray.py'     # the icon beside the clock goes first, so no dead one stays
if ($isRelay -and (Test-Path -LiteralPath $tray)) {
    $trayPy = Find-Python
    if ($trayPy) { try { & $trayPy.Exe $tray --close | Out-Null } catch { } }
}
$n = if ($isRelay) { Stop-RelayProcesses $Target } else { 0 }   # never by a folder that is not Relay's
Say ("Stopped $n process(es) that ran from " + $Target + '.')

Step 'Removing the shortcuts'
foreach ($name in 'Relay Server.lnk', 'Relay Desk Helper.lnk') {
    $p = Join-Path $StartupDir $name
    if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force; Say ("Removed $name") } else { Say ("$name was not there") }
}
$script:Removed += 'the desktop app chip (desk helper) and the Startup shortcuts'
# the game watcher's shortcut is made only where the watcher is installed: only Relay's own is removed
$p = Join-Path $StartupDir 'Relay Game Watch.lnk'
if ((Test-Path -LiteralPath $p) -and (Test-OwnShortcut $p $Target)) { Remove-Item -LiteralPath $p -Force; Say 'Removed Relay Game Watch.lnk' }
foreach ($tn in @($TaskName, $DeskTaskName, $WatchTaskName)) {
    if (-not $tn) { continue }
    # only Relay's own sign-in task: one of the same name that starts something outside this folder stays
    $task = Get-ScheduledTask -TaskName $tn -ErrorAction SilentlyContinue
    $ours = @($task.Actions | Where-Object { $_.Arguments -and $_.Arguments.IndexOf($Target.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase) -ge 0 })
    if ($task -and $ours.Count) {
        try { Unregister-ScheduledTask -TaskName $tn -Confirm:$false -ErrorAction Stop; Say ('Removed the sign-in task "' + $tn + '"') }
        catch { Warn ('Could not remove the sign-in task "' + $tn + '". You can delete it in Task Scheduler.') }
    }
}
foreach ($item in @(@($DesktopDir, 'Relay.lnk', 'Desktop'), @($StartMenuDir, 'Relay.lnk', 'Start menu'),
                    @($DesktopDir, 'Update Relay.lnk', 'Desktop'), @($DesktopDir, 'Relay On Off.lnk', 'Desktop'))) {
    # only Relay's own icon: one of the same name that points elsewhere stays
    $lp = Join-Path $item[0] $item[1]
    if ((Test-Path -LiteralPath $lp) -and (Test-OwnShortcut $lp $Target)) {
        Remove-Item -LiteralPath $lp -Force; Say ('Removed ' + $item[1].Replace('.lnk', '') + ' from your ' + $item[2])
    }
}
$checkLink = Join-Path $StartMenuDir 'Check Relay.lnk'
if (Test-Path -LiteralPath $checkLink) { Remove-Item -LiteralPath $checkLink -Force; Say 'Removed Check Relay from your Start menu' }
Invoke-UninstallNoticeKeys ($isOwn -and $isRelay)
if ($isRelay) {
    foreach ($f in 'Check-Relay.cmd', 'Check-Relay.ps1', 'Message Sharing.cmd') {
        $fp = Join-Path $Target $f
        if (Test-Path -LiteralPath $fp) { Remove-Item -LiteralPath $fp -Force }
    }
}

$helper = Join-Path $Here 'relay_setup.py'
$py = Find-Python
$settingsOk = $false   # the folder is deleted only once the hooks that run files in it are gone from settings.json
if (-not $py -or -not (Test-Path -LiteralPath $helper)) {
    Warn 'I could not take Relay out of your Claude files, because Python or a setup file is missing. To do it by hand, remove: the three Relay hook entries and the relay-router folder in CLAUDE_CODE_PLUGIN_DIRS (settings.json), "relay" under mcpServers (.claude.json), and the block between the relay-pack markers (CLAUDE.md).'
} else {
    Step 'Removing what Relay added to your Claude Code settings (everything else stays)'
    foreach ($l in @(& $py.Exe -I $helper statusline-remove --settings (Join-Path $ClaudeDir 'settings.json') --relay $Target)) { Write-Host ('  ' + $l) }
    $out = & $py.Exe -I $helper settings-remove --settings (Join-Path $ClaudeDir 'settings.json') --relay $Target
    $settingsOk = ($LASTEXITCODE -eq 0)
    foreach ($l in @($out)) { Say $l }
    if (-not $settingsOk) { Warn 'Claude Code''s settings were not changed. Open settings.json and remove the three lines that run Relay (hooks).' }
    else { $script:Removed += 'Relay inside Claude Code' }
    Step 'Removing the Relay tools from Claude Code (only the entry Relay added)'
    $out = & $py.Exe -I $helper mcp-remove --file (Join-Path $ProfileDir '.claude.json') --relay $Target
    foreach ($l in @($out)) { Say $l }
    if ($LASTEXITCODE -ne 0) { Warn 'Remove "relay" under mcpServers in .claude.json by hand.' }
    $partsScript = Join-Path $Here 'Relay-Parts.ps1'
    if ($isRelay -and (Test-Path -LiteralPath $partsScript) -and (Test-Path -LiteralPath (Join-Path $Here 'Relay-Common.ps1'))) {
        # The helpers part (10 Dec 2026): Relay's block in CLAUDE.md and the agent and skill files Relay added, each
        # only while it is still Relay's copy. The same code as the Relay window's Remove button.
        Step 'Removing the helpers for Claude Code (Relay''s CLAUDE.md block, and the agents and skills Relay added)'
        $partArgs = @{ Remove = 'extras'; Target = $Target; ProfileDir = $ProfileDir; StartupDir = $StartupDir; PythonExe = $py.Exe; NoSave = $true }
        try {
            & $partsScript @partArgs
            if ($LASTEXITCODE -eq 0) { $script:Removed += 'the helpers for Claude Code (agents, skills, CLAUDE.md block)' }
            $script:ExtrasDone = $true
        } catch { Warn ('The helpers were not removed: ' + $_.Exception.Message) }
    }
    if (-not $script:ExtrasDone) {
        Step 'Removing the Relay block from your CLAUDE.md'
        $out = & $py.Exe -I $helper claude-md-remove --file (Join-Path $ClaudeDir 'CLAUDE.md')
        foreach ($l in @($out)) { Say $l }
    }
}

Step 'Your Anthropic API key'
Invoke-UninstallKeyStep ([bool]$KeepKey) ([bool]$RemoveKey)

Step 'Your saved free-model keys'
Invoke-UninstallFreeKeys ([bool]$KeepKey) ([bool]$RemoveKey)

Step 'Deleting the install folder'
if ($isRelay -and -not $settingsOk) {
    Warn ('Kept ' + $Target + ' because your Claude Code settings could not be changed. Remove Relay from those settings as said above, then run this uninstaller again or delete the folder by hand.')
} elseif ($isRelay) {
    $n = Stop-RelayProcesses $Target   # again: Claude Code may have started the Relay tools since the first step
    if ($n) { Say ("Stopped $n more process(es) that ran from " + $Target + '.') }
    try {
        Remove-Item -LiteralPath $Target -Recurse -Force
        Say ('Deleted ' + $Target)
    } catch {
        Warn ('Could not delete everything in ' + $Target + ' (a file is in use). Close it and delete the folder by hand.')
    }
} else {
    Warn ($Target + ' does not look like a Relay folder, so I left it alone.')
}

Write-Host ''
if ($script:Removed.Count) {
    Write-Host 'Removed:' -ForegroundColor Cyan
    foreach ($r in $script:Removed) { Say $r }
    Write-Host ''
}
Write-Host 'Left in place on purpose (remove them yourself if you want):' -ForegroundColor Cyan
Say ('autoCompactWindow in ' + (Join-Path $ClaudeDir 'settings.json') + ': delete that line.')
Say ('CLAUDE_CODE_SUBAGENT_MODEL in the env block of the same file: delete that line to put helpers back on your main model.')
if (-not $script:ExtrasDone) {
    Say ('Agents: Remove-Item "' + (Join-Path $ClaudeDir 'agents') + '\Explore.md", ...\quick-edit.md, ...\builder.md, ...\architect.md')
    Say ('Skills: Remove-Item -Recurse "' + (Join-Path $ClaudeDir 'skills\app-build-rules') + '", "' + (Join-Path $ClaudeDir 'skills\refresh-chats') + '"')
}
Say 'Extra add-ons for Claude: claude plugin uninstall claude-mem@thedotmack   (and superpowers@claude-plugins-official, andrej-karpathy-skills@karpathy-skills)'
Say 'Relay in your browser: open brave://extensions (or chrome://extensions), then Remove on the "Relay model picker" card.'
Say 'The Chat tab text: delete the Relay paragraph in Claude, Settings, Your Claude, Instructions.'
Write-Host ''
if ($isRelay -and -not $settingsOk) { Write-Host 'NOT FINISHED. Relay is still on this PC: see the note above.' -ForegroundColor Yellow; exit 1 }
Write-Host 'Done.' -ForegroundColor Green
exit 0
