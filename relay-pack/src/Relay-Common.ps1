# Shared by Install-Relay.ps1 and Check-Relay.ps1 (dot-sourced, never run on its own).
# The caller sets these before it uses anything here:
#   $Target $ProfileDir $ClaudeDir $FakeBin $IsThrowaway $MayInstall $PythonExe $Here
# $FakeBin and the RELAY_TEST_* variables exist for tests only: while $FakeBin is set no real tool runs, no real
# program is opened and nothing is copied to the real clipboard.

# Shortcuts are written and read through the Unicode shell interface (Relay\app\ShellLink.ps1, 14 Dec 2026): the
# pack keeps it in Relay\app, an installed copy in app. Without it Get-RelayLink falls back to WScript.Shell.
foreach ($slp in (Join-Path $PSScriptRoot 'app\ShellLink.ps1'), (Join-Path $PSScriptRoot 'Relay\app\ShellLink.ps1')) {
    if (Test-Path -LiteralPath $slp) { . $slp; break }
}
if (-not (Get-Command Get-RelayLink -ErrorAction SilentlyContinue)) {
    function Get-RelayLink([string]$Path) { return (New-Object -ComObject WScript.Shell).CreateShortcut($Path) }
}

function Say([string]$text)  { Write-Host ('  ' + $text) }
function Warn([string]$text) { Write-Host ('  NOTE: ' + $text) -ForegroundColor Yellow }
# What is being installed or changed right now: the setup window shows these lines live, under the step they belong to.
function Now([string]$text)  { Say $text; if ($SetupUi) { Send-Relay ([ordered]@{ t = 'now'; text = $text }) } }

# ---- Public edition: a pack with Relay\edition.json saying public and no activation_policy.json needs no PIN activation
function Test-PublicEdition([string]$RelayDir) {
    try {
        $ed = Join-Path $RelayDir 'edition.json'
        if (-not (Test-Path -LiteralPath $ed)) { return $false }
        if (Test-Path -LiteralPath (Join-Path $RelayDir 'activation_policy.json')) { return $false }
        return ((Get-Content -Raw -LiteralPath $ed | ConvertFrom-Json).edition -eq 'public')
    } catch { return $false }
}
function Get-Inviter([string]$Friend, [string]$Public) {
    # Which of the two sentences fits this copy: nobody invited the person who has the public edition.
    $dir = Join-Path $PSScriptRoot 'Relay'      # the pack being installed; else the installed copy
    if (-not (Test-Path -LiteralPath $dir)) { $dir = $Target }
    if (Test-PublicEdition $dir) { return $Public }
    return $Friend
}

# ---- tests only: what would have been opened or copied
function Write-Action([string]$line) {
    if (-not ($FakeBin -and $env:RELAY_TEST_ACTIONS)) { return }
    for ($i = 1; ; $i++) {      # the test reads this file while it is written: try again for up to about 2.5 s
        try { Add-Content -LiteralPath $env:RELAY_TEST_ACTIONS -Value $line -Encoding ASCII -ErrorAction Stop; return }
        catch { if ($i -ge 50) { throw }; Start-Sleep -Milliseconds 50 }
    }
}
function Open-Thing([string]$What, [string]$Args2 = '') {
    # Opens a folder, a page or a program. In a test it only writes down what it would have opened.
    if ($FakeBin) { Write-Action ('OPEN ' + $What + $(if ($Args2) { ' ' + $Args2 })); return $true }
    if ($IsThrowaway) { return $false }
    try {
        if ($Args2) { Start-Process -FilePath $What -ArgumentList $Args2 } else { Start-Process -FilePath $What }
        return $true
    } catch { return $false }
}
function Copy-ToClipboard([string]$Text) {
    if ($FakeBin) { Write-Action ('CLIP ' + ($Text -replace '\s+', ' ').Trim()); return $true }
    if ($IsThrowaway) { return $false }
    try { Set-Clipboard -Value $Text; return $true } catch { return $false }
}
# ---- how each part starts (10 Dec 2026: no VBScript). A Windows with the VBScript feature switched off has no script
# engine for .vbs files, so nothing starts through a .vbs any more: the Python parts run pythonw.exe (no window by
# itself) and so does the desk helper (deskhelper\start.py starts its powershell.exe with no console: in a sign-in task
# -WindowStyle Hidden only minimises Windows Terminal, 2 Jan 2027); the Relay window runs powershell.exe with
# -WindowStyle Hidden, from a shortcut. The Start-*.vbs files stay in the folder
# for anyone who still double-clicks one; nothing here depends on them. One definition, used by the sign-in tasks,
# the Startup and Start menu shortcuts and every starter: Exe, Arguments, Dir (the working folder), Marker (the file
# a task or shortcut of this Relay names, so it can be told from something else).
function Get-RelayPythonw {
    # The pythonw.exe the installer saved (pythonw.path), else the usual place, else the one on PATH.
    $f = Join-Path $Target 'pythonw.path'
    if (Test-Path -LiteralPath $f) {
        try {
            $p = ([string](Get-Content -LiteralPath $f -TotalCount 1)).Trim()
            if ($p -and (Test-Path -LiteralPath $p)) { return $p }
        } catch { }
    }
    $own = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Programs\Python\Python314\pythonw.exe'
    if (Test-Path -LiteralPath $own) { return $own }
    $c = Get-Command 'pythonw.exe' -ErrorAction SilentlyContinue
    if ($c -and $c.Source) { return $c.Source }
    return 'pythonw.exe'
}
function Get-RelayLaunch([string]$Role) {
    # $Role: 'server', 'desk' (desk helper), 'watch' (game watcher, only where gamewatch.py is installed) or 'app' (the
    # Relay window). $null for anything else, or for the watcher where it is not installed.
    $ps = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
    switch ($Role) {
        'server' {
            $m = Join-Path $Target 'server.py'
            # a 6.8 server stops at once on --keep: a setup that ends early starts the old one again
            $keep = $(if ((Test-Path -LiteralPath $m) -and -not (Select-String -LiteralPath $m -SimpleMatch '--keep' -Quiet)) { '' } else { ' --keep' })
            return [pscustomobject]@{ Role = $Role; Exe = (Get-RelayPythonw); Arguments = ('"' + $m + '" --no-browser' + $keep); Dir = $Target; Marker = $m }
        }
        'watch' {
            $m = Join-Path $Target 'gamewatch.py'
            if (-not (Test-Path -LiteralPath $m)) { return $null }
            return [pscustomobject]@{ Role = $Role; Exe = (Get-RelayPythonw); Arguments = ('"' + $m + '"'); Dir = $Target; Marker = $m }
        }
        'desk' {
            $m = Join-Path $Target 'deskhelper\DeskHelper.ps1'
            return [pscustomobject]@{ Role = $Role; Exe = (Get-RelayPythonw); Arguments = ('"' + (Join-Path $Target 'deskhelper\start.py') + '" "' + $m + '" -NoAuto'); Dir = $Target; Marker = $m }
        }
        'app' {
            $m = Join-Path $Target 'app\RelayApp.ps1'      # its folder is the Windows folder: an open window must not hold the install folder
            return [pscustomobject]@{ Role = $Role; Exe = $ps; Arguments = ('-NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $m + '"'); Dir = $env:WINDIR; Marker = $m }
        }
    }
    return $null
}
function Start-Hidden([string]$Role) {
    # Starts one part with no window and no VBScript. A part that is not installed is skipped.
    $l = Get-RelayLaunch $Role
    if (-not $l) { return }
    if ($FakeBin) { Write-Action ('START ' + $Role + ' ' + $l.Exe + ' ' + $l.Arguments); return }
    Start-Process -FilePath $l.Exe -ArgumentList $l.Arguments -WorkingDirectory $l.Dir -WindowStyle Hidden
}
function Test-ClaudeAppRunning {
    # The Claude desktop app has a window; Claude Code in a terminal does not count.
    if ($FakeBin) { return ($env:RELAY_TEST_CLAUDE_RUNNING -eq '1') }
    if ($IsThrowaway) { return $false }
    try { return [bool](@(Get-Process -Name 'Claude' -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 }).Count) }
    catch { return $false }
}

# ---- the setup window (Relay-Setup.exe). Only Install-Relay.ps1 sets $SetupUi; Check Relay never does.
function Send-Relay($Message) {
    # One "##relay " line with one JSON object, which the window reads. It never goes through the pipeline.
    [Console]::Out.WriteLine('##relay ' + (ConvertTo-Json -InputObject $Message -Compress -Depth 6))
}
function Read-UiAnswer([string]$Id, [string]$Kind, [string]$Prompt, $Data) {
    # Asks the window and takes one line from the input. $null = the input is closed: nobody can answer.
    Send-Relay ([ordered]@{ t = 'ask'; id = $Id; kind = $Kind; prompt = $Prompt.Trim(); data = $Data })
    $t = [Console]::In.ReadLine()
    if ($null -eq $t) { return $null }
    return $t.TrimStart([char]0xFEFF)
}

# ---- asking questions (never waits when nobody can answer)
function Test-CanAsk {
    if ($SetupUi) { return $true }
    $redirected = [Console]::IsInputRedirected -and -not ($FakeBin -and $env:RELAY_TEST_INTERACTIVE)
    return ((-not $redirected) -and [Environment]::UserInteractive)
}
function Read-Answer([string]$Prompt, [string]$Ask = '', $Data = @{}, [string]$Kind = 'choice') {
    # The typed line, or $null when nobody can answer. $Ask, $Data and $Kind are for the setup window only.
    if ($SetupUi) { return (Read-UiAnswer $Ask $Kind $Prompt $Data) }
    if (-not (Test-CanAsk)) { return $null }
    # Written separately: Read-Host does not always print its own prompt.
    Write-Host $Prompt -NoNewline
    try {
        if ($FakeBin -and $env:RELAY_TEST_INTERACTIVE) { $t = [Console]::In.ReadLine(); Write-Host ''; return $t }
        return [string](Read-Host)
    } catch { Write-Host ''; return $null }
}
function Read-Secret([string]$Prompt, [string]$Ask = '', $Data = @{}) {
    # What was typed without showing it (trimmed), or $null when nobody can answer.
    if ($SetupUi) { $t = Read-UiAnswer $Ask 'secret' $Prompt $Data; if ($null -eq $t) { return $null }; return $t.Trim() }
    if (-not (Test-CanAsk)) { return $null }
    try {
        if ($FakeBin -and $env:RELAY_TEST_INTERACTIVE) { Write-Host $Prompt -NoNewline; $t = [Console]::In.ReadLine(); Write-Host ''; if ($null -eq $t) { return $null }; return $t.Trim() }
        $secure = Read-Host -Prompt $Prompt -AsSecureString
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try { return ([Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)).Trim() } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    } catch { Write-Host ''; return $null }
}

# ---- tools: finding, running quietly
function Find-Tool([string]$Name) {
    # The full path of a command on PATH, or $null. In a test only the fakes count, so a real tool can never run.
    foreach ($c in @(Get-Command $Name -CommandType Application -All -ErrorAction SilentlyContinue)) {
        if (-not $FakeBin -or $c.Source.StartsWith($FakeBin.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { return $c.Source }
    }
    return $null
}

function Find-Python([string[]]$Also = @()) {
    # Returns @{ Exe = full path of python.exe; Version = 'x.y' } for Python 3.11 or newer, or $null.
    $tries = @()
    if ($PythonExe) { $tries += ,@($PythonExe) }
    $tries += ,@('py', '-3')
    $tries += ,@('python')
    foreach ($a in $Also) { $tries += ,@($a) }
    foreach ($t in $tries) {
        try {
            $exe = $t[0]
            if ($FakeBin -and ($exe -eq 'py' -or $exe -eq 'python')) { $exe = Find-Tool $exe; if (-not $exe) { continue } }
            $pre = @(); if ($t.Count -gt 1) { $pre = $t[1..($t.Count - 1)] }
            # UTF-8 both ways, so a path with letters outside the console code page (a user name with accents or other scripts) is not damaged.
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
            $ver = [int]$lines[0]
            if ($ver -ge 311 -and (Test-Path -LiteralPath $lines[1])) {
                return @{ Exe = [string]$lines[1]; Version = ('{0}.{1}' -f [math]::Floor($ver / 100), ($ver % 100)) }
            }
        } catch { }
    }
    return $null
}

function Update-ToolPath {
    # A new install changes PATH in the registry, not in this window: add what is new there.
    if ($FakeBin) { $saved = @(([string]$env:RELAY_TEST_REGISTRY_PATH).Split(';')) }
    else { $saved = @((@([Environment]::GetEnvironmentVariable('Path', 'Machine'), [Environment]::GetEnvironmentVariable('Path', 'User')) -join ';').Split(';')) }
    foreach ($d in $saved) {
        if ($null -ne $script:SeenPath -and $d -and $script:SeenPath -notcontains $d) { Now ('Added to your PATH (environment variable): ' + $d) }
    }
    $script:SeenPath = $saved
    # uv and Bun use these two folders: looked in here even before they are on the saved PATH
    if (-not $FakeBin) { $saved += (Join-Path $env:USERPROFILE '.local\bin'), (Join-Path $env:USERPROFILE '.bun\bin') }
    foreach ($d in $saved) {
        if ($d -and (($env:Path -split ';') -notcontains $d)) { $env:Path = $env:Path.TrimEnd(';') + ';' + $d }
    }
}

# Lines a tool prints that only confuse: "restart your shell", "Path environment variable modified", spinners.
$ToolNoise = '(?i)restart (your |the )?(shell|terminal|command)|path environment variable|^\s*[-\\|/]*\s*$'

function Invoke-Tool([string]$Exe, [string[]]$Arguments) {
    # Runs a tool and hides what it prints. $true when it worked. When it fails, what it printed is shown (minus the
    # noise above). It never stops the installer.
    $ErrorActionPreference = 'Continue'
    $lines = @()
    $ok = $false
    try {
        # In the setup window the input is the window's: the tool gets an empty one, so it can never wait on it.
        if ($SetupUi) { $lines = @($null | & $Exe @Arguments 2>&1 | ForEach-Object { [string]$_ }) }
        else { $lines = @(& $Exe @Arguments 2>&1 | ForEach-Object { [string]$_ }) }
        $ok = ($LASTEXITCODE -eq 0)
    } catch { $lines = @($_.Exception.Message); $ok = $false }
    if (-not $ok) {
        foreach ($l in $lines) { if ($l -notmatch $ToolNoise) { Write-Host ('    ' + $l.TrimEnd()) } }
    }
    return $ok
}

$toolList = @(
    @{ Cmd = 'git';    Id = 'Git.Git';              About = 'Git (downloads the plugins)' },
    @{ Cmd = 'node';   Id = 'OpenJS.NodeJS.LTS';    About = 'Node.js 20.12 or newer (runs plugin code)' },
    @{ Cmd = 'bun';    Id = 'Oven-sh.Bun';          About = 'Bun (runs claude-mem)' },
    @{ Cmd = 'uv';     Id = 'astral-sh.uv';         About = 'uv (installs Python tools)' },
    @{ Cmd = 'claude'; Id = 'Anthropic.ClaudeCode'; About = 'Claude Code, the "claude" command (installs the plugins)' }
)
$MemPlugin = 'claude-mem@thedotmack'
$plugins = @(
    @{ Label = 'claude-mem plugin (remembers what each session did and loads a summary at the next start)'
       Market = 'thedotmack/claude-mem'; Install = 'claude-mem@thedotmack' },
    @{ Label = 'superpowers plugin (planning, debugging and testing skills)'
       Market = 'anthropics/claude-plugins-official'; Install = 'superpowers@claude-plugins-official' },
    @{ Label = 'karpathy skills plugin (keeps code changes small and checked)'
       Market = 'multica-ai/andrej-karpathy-skills'; Install = 'andrej-karpathy-skills@karpathy-skills' }
)

# ---- claude-mem's three tiers (owner, 30 Dec 2026): 'full', 'light' or 'off', remembered in setup-state.json.
# Light (claude-mem 17.0.2), the one table: notes, the summaries at the start of a chat and word search stay; search by
# meaning (chroma, a big download through uv) is left out. It must be written before claude-mem's first start.
$ClaudeMemLight = [ordered]@{
    CLAUDE_MEM_CHROMA_ENABLED = 'false'
    CLAUDE_MEM_MAX_CONCURRENT_AGENTS = '1'
    CLAUDE_MEM_CLAUDE_OBSERVATION_BATCH_SIZE = '8'
    CLAUDE_MEM_SKIP_SUBAGENT_OBSERVATIONS = 'true'
    CLAUDE_MEM_MODEL = 'haiku'
}
function Get-PcSize {
    # The one place that maps this PC to a tier. Windows reports a little under what is fitted (a 16 GB laptop says
    # about 15.7). No answer from Windows: Light. RELAY_TEST_PC = 'GB,cores' stands in during tests.
    $gb = 0.0; $cores = 0
    if ($env:RELAY_TEST_PC -and ($FakeBin -or $IsThrowaway)) { $gb, $cores = [double[]]($env:RELAY_TEST_PC -split ',') }
    else {
        try {
            $gb = (Get-CimInstance Win32_ComputerSystem -ErrorAction Stop).TotalPhysicalMemory / 1GB
            $cores = (Get-CimInstance Win32_Processor -ErrorAction Stop | Measure-Object NumberOfCores -Sum).Sum
        } catch { }
    }
    $fewCores = ($cores -gt 0 -and $cores -le 2)
    $best = 'light'
    if ($fewCores -or ($gb -gt 0 -and $gb -lt 7)) { $best = 'off' } elseif ($gb -gt 16.5) { $best = 'full' }
    $words = $(if ($gb -gt 0) { '' + [math]::Round($gb) + ' GB of memory' } else { 'an unknown amount of memory' })
    if ($fewCores) { $words += ' and ' + $cores + ' cores' }
    return @{ Best = $best; Words = $words }
}
function Get-MemoryChoice($State) {
    # What was chosen before, else what fits this PC.
    if ($State.claudemem) { return [string]$State.claudemem }
    return (Get-PcSize).Best
}
function Test-MemoryWanted($State, $Have) {
    # claude-mem is there, or it was chosen in a setup. Never chosen (a copy from before the tiers): not missing.
    return ($Have -contains $MemPlugin) -or ($State.claudemem -and $State.claudemem -ne 'off')
}
function Get-ClaudeMemDir {
    if ($env:CLAUDE_MEM_DATA_DIR) { return $env:CLAUDE_MEM_DATA_DIR }
    return (Join-Path $ProfileDir '.claude-mem')
}
function Get-ClaudeMemTier {
    # The tier of a claude-mem that is already there, read from its own settings.
    try { if ((Get-Content -Raw -LiteralPath (Join-Path (Get-ClaudeMemDir) 'settings.json') -ErrorAction Stop | ConvertFrom-Json).CLAUDE_MEM_CHROMA_ENABLED -eq 'false') { return 'light' } } catch { }
    return 'full'
}
function Select-Wanted($List, [bool]$Memory) {
    # Without memory, claude-mem and what only it needs (Bun) are not wanted. uv stays: MarkItDown needs it.
    return @($List | Where-Object { $Memory -or -not ($_.Cmd -eq 'bun' -or $_.Install -eq $MemPlugin) })
}

function Test-ToolReady($Tool) {
    $path = Find-Tool $Tool.Cmd
    if (-not $path) { return $false }
    if ($Tool.Cmd -ne 'node') { return $true }
    try { return ([version](([string](& $path --version)).Trim().TrimStart('v') -replace '-.*$', '')) -ge [version]'20.12' }
    catch { return $false }
}

function Get-WingetArgs([string]$Id) { return @('install', '-e', '--id', $Id, '--accept-package-agreements', '--accept-source-agreements') }
function Get-WingetCommand([string]$Id) { return 'winget ' + ((Get-WingetArgs $Id) -join ' ') }

function Install-Tool($Tool) {
    Now ('Installing ' + $Tool.About)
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

function Get-ClaudeList([string[]]$Arguments) {
    # The items of a "claude ... --json" list, or nothing when claude is missing or cannot say.
    $claude = Find-Tool 'claude'
    if (-not $claude) { return }
    try {
        if ($SetupUi) { $out = $null | & $claude @Arguments } else { $out = & $claude @Arguments }
        if ($LASTEXITCODE -ne 0) { return }
        $parsed = ($out -join "`n") | ConvertFrom-Json
        $parsed | ForEach-Object { $_ }
    } catch { }
}
function Get-PluginIds { Get-ClaudeList @('plugin', 'list', '--json') | ForEach-Object { $_.id } }

# ---- the person's own Claude plan (smart_router.plan): no key, Relay's picks run through their own Claude Code.
# relay_setup.py asks `claude auth status` and writes the switch. No password or sign-in file is ever read here.
$PlanLabel = 'Your Claude plan'
$PlanWords = @{
    ok         = 'Claude Code is signed in to your Claude plan.'
    not_found  = 'Claude Code (the "claude" command) is not on this PC yet.'
    signed_out = 'Claude Code is not signed in yet.'
    not_plan   = 'Relay needs a paid Claude plan. This Claude Code is signed in with a free account, or one that charges for each use.'
    old        = 'Your Claude Code is too old for Relay.'
    failed     = 'Claude Code did not answer.'
    no_answer  = 'Your Claude plan did not answer a test question.'
    untested   = 'Claude Code was not checked.'
}
$PlanFix = 'Sign in with a Pro, Max, Team or Enterprise account: open "Check Relay" in the Start menu.'
$PlanAgain = 'The Claude app and claude.ai in your browser do not sign in Claude Code, so you sign in once more.'
$PlanLater = 'Relay is installed. Sign in to Claude to start. Relay starts by itself once you do.'
$PlanNotYet = 'Relay is installed, but it cannot use your Claude plan yet, so its picks are simple guesses. Open "Check Relay" in the Start menu to finish.'
$ClaudeAppUrl = 'https://claude.ai/claude-code/desktop-download?platform=win'
$script:PlanEmail = ''; $script:PlanType = ''; $script:PlanTest = ''; $script:PlanWhy = ''

function Invoke-PlanHelper($Py, [string[]]$Arguments) {
    # What relay_setup.py prints for one plan-* command, or '' when it cannot say.
    if (-not $Py) { return '' }
    $oldEnc = $null      # it prints UTF-8: a path with an accent in the user name must not be damaged
    try { $oldEnc = [Console]::OutputEncoding; [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { $oldEnc = $null }
    try { return (@(& $Py.Exe -I (Join-Path $Here 'relay_setup.py') @Arguments) -join "`n") } catch { return '' }
    finally { if ($oldEnc) { try { [Console]::OutputEncoding = $oldEnc } catch { } } }
}
function Test-PlanOn($Py) { return ((Invoke-PlanHelper $Py @('plan-get', '--relay', $Target)) -match 'PLAN-SWITCH: on') }
function Test-KeyChosen($Py) {
    # A saved key and a plain "off": the person uses their API key, and only they switch it back.
    return ([bool](Get-SavedVar 'RELAY_ANTHROPIC_API_KEY') -and (Invoke-PlanHelper $Py @('plan-get', '--relay', $Target)) -match 'PLAN-SWITCH: off')
}
function Set-PlanSwitch($Py, [string]$State) {
    # On, also when free, signed out or missing: the server refuses a sign-in that costs money, so Relay starts by itself
    # once a paid plan is signed in. Setup never writes "off", also with a saved key: an "off" is always the person's own
    # choice, so a key never goes on being charged because the plan was busy on the day of an update.
    if ($State -eq 'untested' -or (Test-KeyChosen $Py)) { return $true }
    [void](Invoke-PlanHelper $Py @('plan-set', '--relay', $Target, 'on'))
    return ($LASTEXITCODE -eq 0)
}
function Get-PlanState($Py) {
    # A test run without fake tools never calls the real claude. The e-mail is only ever shown on this PC's screen.
    if (-not $MayInstall) { return 'untested' }
    $out = Invoke-PlanHelper $Py @('plan-check')
    $script:PlanEmail = $(if ($out -match '(?m)^EMAIL: (.+?)\s*$') { $Matches[1] } else { '' })
    $script:PlanType = $(if ($out -match '(?m)^TYPE: (.+?)\s*$') { $Matches[1] } else { '' })
    if ($out -match 'PLAN: (ok|not_found|signed_out|not_plan|old|failed)') { return $Matches[1] }
    return 'untested'
}
function Test-PlanAnswer($Py) {
    # One tiny real question on the person's plan: setup says "finished" only after an answer.
    $out = Invoke-PlanHelper $Py @('plan-test')
    $script:PlanTest = $(if ($out -match 'TEST: ok') { 'ok' } else { 'failed' })
    $script:PlanWhy = $(if ($out -match 'TEST: failed ([^\r\n]+)') { $Matches[1] } else { '' })
}
function Get-ClaudeExe($Py) { return (Invoke-PlanHelper $Py @('plan-exe')).Trim() }     # '' when there is none
function Start-PlanProgram([string]$Exe, [string[]]$Arguments) {
    # From the setup window the program gets a window of its own: there a sign-in code can be pasted and progress is seen.
    $how = @{ FilePath = $Exe; ArgumentList = $Arguments; PassThru = $true }
    if (-not $SetupUi -or $FakeBin) { $how.NoNewWindow = $true }
    try { return (Start-Process @how) } catch { return $null }
}
function Wait-PlanProgram($Run, [string]$State, [int]$Minutes) {
    # Never waits for ever: 'ended' by itself, 'stopped' by the person, or 'late' after $Minutes. The setup window has a
    # Stop button and asks again every few seconds; in a window of its own Ctrl+C stops the setup.
    $end = (Get-Date).AddMinutes($Minutes)
    $why = 'ended'
    while (-not $Run.HasExited) {
        if ((Get-Date) -gt $end) { $why = 'late'; break }
        if ($SetupUi) {
            $a = Read-Answer 'Waiting' 'plan' @{ state = $State }
            if ($null -eq $a -or $a -match '^\s*s') { $why = 'stopped'; break }
        }
        Start-Sleep -Milliseconds 500
    }
    if ($why -ne 'ended') { try { & taskkill.exe /PID $Run.Id /T /F 2>$null | Out-Null } catch { } }
    return $why
}
function Invoke-PlanLogin($Py) {
    # The person signs in themselves, in their browser. Nothing typed there passes through Relay. Returns '' or what went wrong.
    $claude = Get-ClaudeExe $Py
    Say 'Your browser opens now. Sign in there with your Claude account. Relay never sees your password.'
    $run = $(if ($claude) { Start-PlanProgram $claude @('auth', 'login', '--claudeai') })
    if (-not $run) { return 'The sign-in did not start. Try again, or finish later.' }
    if ((Wait-PlanProgram $run 'waiting' 10) -eq 'late') { return 'The sign-in did not finish in 10 minutes. Try again, or finish later.' }
    return ''
}
function Install-ClaudeCode($Py) {
    # Anthropic's own installer first (it needs no admin rights), winget second. Returns '' or what went wrong.
    Now 'Installing Claude Code'
    foreach ($way in 'powershell', 'winget') {
        $tool = Find-Tool $way
        if (-not $tool) { continue }
        $arguments = $(if ($way -eq 'winget') { Get-WingetArgs 'Anthropic.ClaudeCode' } else { @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', 'irm https://claude.ai/install.ps1 | iex') })
        $run = Start-PlanProgram $tool $arguments
        if (-not $run) { continue }
        if ((Wait-PlanProgram $run 'installing' 20) -eq 'stopped') { return 'You stopped the install.' }
        Update-ToolPath
        if (Get-ClaudeExe $Py) { $script:InstalledTools = $true; return '' }
    }
    return ('Claude Code could not be installed here. Your PC may block installs. Finish later, then ' + (Get-Inviter 'ask the person who invited you.' 'ask Claude on claude.ai what to do.'))
}
function Read-PlanAnswer([string]$Prompt, $Py, [string]$State, [string]$Problem) {
    # 'r' = look again: a step got done outside this setup, so it goes on by itself. The setup window sends it on a timer.
    $data = @{ state = $State; error = $Problem; why = $script:PlanWhy; email = $(if ($State -eq 'account') { $script:PlanEmail } else { '' }) }
    if ($SetupUi -or $FakeBin -or $State -notin 'not_found', 'signed_out' -or -not (Test-CanAsk)) { return (Read-Answer $Prompt 'plan' $data) }
    Write-Host $Prompt -NoNewline
    try {
        $next = [DateTime]::Now.AddSeconds(5)
        while (-not [Console]::KeyAvailable) {
            Start-Sleep -Milliseconds 200
            if ([DateTime]::Now -lt $next) { continue }
            if ((Get-PlanState $Py) -ne $State) { Write-Host ''; return 'r' }
            $next = [DateTime]::Now.AddSeconds(5)
        }
    } catch { }     # a console that cannot say: it waits for Enter
    try { return [string](Read-Host) } catch { Write-Host ''; return $null }
}
function Show-ClaudeSteps([string]$State) {
    # The three things Relay needs, "OK" beside each one that is done.
    foreach ($s in @(@('Claude Code', ($State -notin 'not_found', 'old')), @('Signed in', ($State -in 'ok', 'not_plan', 'no_answer')), @('Paid plan', ($State -in 'ok', 'no_answer')))) {
        if ($s[1]) { Write-Host ('  OK       ' + $s[0]) -ForegroundColor Green } else { Write-Host ('  NOT YET  ' + $s[0]) -ForegroundColor Yellow }
    }
}
function Invoke-PlanStep($Py, [bool]$Ask) {
    # Says how Relay works on the plan; when $Ask, helps with Claude Code and the sign-in. Returns the state it ends in.
    Say 'Relay chooses a model for each message using your own Claude plan, through Claude Code.'
    Say 'Claude Code needs a paid Claude plan (Pro, Max, Team or Enterprise). Choosing a model uses a little of that plan.'
    Say 'When your plan reaches its limit, Relay still suggests a model, only less cleverly, until the limit starts again. Nothing is charged.'
    Say 'To choose a model, Relay sends your message to Claude on your own plan.'
    Say 'Your chat text stays on this PC, apart from that.'
    Say (Get-Inviter 'Only numbers are shared, never words: daily use counts and daily saving totals. They carry your invite id, so that person can tell which are yours.' 'This public edition sends no numbers and no words to its author.')
    if ($Ask) { Say ('The Claude app is an extra, not needed. To get it: ' + $ClaudeAppUrl) }
    $said = ''; $problem = ''; $tried = ''; $confirmed = ''; $tested = ''
    $script:PlanTest = ''
    while ($true) {
        $st = Get-PlanState $Py
        if ($st -eq 'ok') {
            if ($Ask -and $script:PlanEmail -and $confirmed -ne $script:PlanEmail -and (Test-CanAsk)) {
                $kind = $(if ($script:PlanType) { ' (' + $script:PlanType + ')' })
                $a = Read-PlanAnswer ('  Relay will use ' + $script:PlanEmail + $kind + '. Is this the one with your paid plan? Press Enter for yes, or type L to sign in with another account (Claude Code on this PC changes too): ') $Py 'account' $problem
                if ($null -ne $a -and $a -match '^\s*l') { $problem = Invoke-PlanLogin $Py; $tested = ''; continue }
                $confirmed = $script:PlanEmail
            }
            if (-not $tested) { Test-PlanAnswer $Py; $tested = $script:PlanTest }
            if ($script:PlanTest -ne 'ok') { $st = 'no_answer' }
        }
        if ($said -ne $st) {
            $said = $st
            if ($st -ne 'untested') { Show-ClaudeSteps $st }
            Say $PlanWords[$st]
            if ($st -eq 'no_answer' -and $script:PlanWhy) { Say ('It said: ' + $script:PlanWhy) }
            if ($st -eq 'not_plan') { Say $PlanFix }
            if ($st -eq 'signed_out') { Say $PlanAgain }
        }
        if (-not $Ask -or $st -in 'ok', 'untested') { return $st }
        if ($tried -eq $st -and -not $problem -and $st -notin 'not_plan', 'no_answer') { $problem = 'That did not finish. Try again, or finish later.' }
        $tried = ''
        if ($problem) { Say $problem }
        $prompt = switch ($st) {
            'not_found'  { '  Press Enter to Install Claude Code (click Yes if Windows asks), or type S to Finish later: ' }
            'old'        { '  Press Enter to install a new Claude Code, or type S to Finish later: ' }
            'signed_out' { '  Press Enter to Sign in to Claude (your browser opens), or type S to Finish later: ' }
            'not_plan'   { '  Press Enter to Finish later, or type L to sign in with your paid plan (Claude Code on this PC changes to that account): ' }
            default      { '  Press Enter to try again, or type S to Finish later: ' }
        }
        $a = Read-PlanAnswer $prompt $Py $st $problem
        if ($a -eq 'r') { continue }
        if ($null -eq $a -or $a -match '^\s*s' -or ($st -eq 'not_plan' -and $a -notmatch '^\s*l')) { return $st }
        $problem = ''; $tried = $st; $tested = ''
        if ($st -in 'not_found', 'old') {
            if ($NoTools) { Say ('Not installed (-NoTools). Run: ' + (Get-WingetCommand 'Anthropic.ClaudeCode')); return $st }
            $problem = Install-ClaudeCode $Py
        } elseif ($st -in 'signed_out', 'not_plan') { $problem = Invoke-PlanLogin $Py }
    }
}

# ---- saved user variables (the free-model keys)
# This code never reads, copies, creates, changes or removes ANTHROPIC_API_KEY (Claude Code reads it and can bill that key).
function Get-SavedVar([string]$Name) {
    # A test run (fake tools, or a throwaway profile) never reads or writes the real user variables.
    $v = $null
    if (-not ($FakeBin -or $IsThrowaway)) { $v = [Environment]::GetEnvironmentVariable($Name, 'User') }
    if (-not $v) { $v = [Environment]::GetEnvironmentVariable($Name, 'Process') }
    return $v
}
function Set-UserVar([string]$Name, $Value) { Write-Action ('SETVAR ' + $Name); [Environment]::SetEnvironmentVariable($Name, $Value, $(if ($FakeBin -or $IsThrowaway) { 'Process' } else { 'User' }))
    Now ('Set the environment variable ' + $Name + ' (only for your Windows user)')
}

# ---- free AI models for side work (the offload): a choice at install time, for everyone (4 Dec 2026)
# A provider key goes only into the user environment variable its provider reads, through the one function Set-UserVar:
# never a file, never a log, never shown. Relay itself never calls a paid model. An update never asks and never changes the choice.
# 13 Dec 2026 (owner: "You can ask people to set it up or skip it"): the words a friend reads. The Mac twin is
# relay/free_keys.py WORDS (the same lines, "this computer" for "this PC"). A yes with a working key writes
# data\free_models.json (the copy's own choice, kept by updates); in a friend copy only that file turns free models on.
$FreeTitle = 'Free models (optional)'
$FreeWords = @(
    'What it does: simple messages (rewording, summaries, short explanations) and small side tasks can be answered free by Groq instead of Claude. This saves your Claude usage.',
    'Private or sensitive text never leaves this PC: passwords, keys, codes, card, bank and ID numbers and health details are never sent, in a file or anywhere else.',
    'What you need: one free Groq key from console.groq.com (no card). Groq does not train on what it gets. It takes about two minutes. Or skip this step.',
    'You can switch it off any time in the Relay window.'
)
# getting the key, step by step (rule 250: one provider, guided). The setup window and the Relay window say the same.
$FreeSteps = @(
    'Open https://console.groq.com/keys in your browser.',
    '1. Sign in, or make a free account with Google or your email address. The page says that continuing accepts Groq''s Services Agreement, so read it there and decide for yourself.',
    '2. Press Create API Key and give it any name, for example Relay.',
    '3. Press Copy. Groq shows the key only once.'
)
$script:FreeKeyNames = @()
$FreeProviders = @(
    @{ Id = 'groq'; Var = 'GROQ_API_KEY'; Label = 'Groq'; Base = 'https://api.groq.com/openai/v1'; Path = '/models'; Where = 'console.groq.com, free, no card' }
)

function Get-CopyKind([string]$RelayDir) {
    # 'friend' = a copy with activation_policy.json (or the public edition, which is nobody's own copy); 'owner' = no policy file.
    if (Test-Path -LiteralPath (Join-Path $RelayDir 'activation_policy.json')) { return 'friend' }
    if (Test-PublicEdition $RelayDir) { return 'friend' }
    return 'owner'
}

function Test-FreeKey([string]$ProviderId, [string]$Secret) {
    # ONE tiny free call (the provider's own list or key check: no tokens used). Returns @{ Kind; Code }:
    #   ok | refused (wrong key) | busy (429 or 5xx) | offline | unknown
    $p = @($FreeProviders | Where-Object { $_.Id -eq $ProviderId })[0]
    if (-not $p) { return @{ Kind = 'unknown'; Code = 0 } }
    $base = $p.Base
    if ($FakeBin -and $env:RELAY_TEST_FREE_URL) { $base = $env:RELAY_TEST_FREE_URL.TrimEnd('/') + '/' + $p.Id }
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $r = Invoke-WebRequest -UseBasicParsing -Method Get -Uri ($base.TrimEnd('/') + $p.Path) `
            -Headers @{ Authorization = ('Bearer ' + $Secret) } -UserAgent 'Relay-Setup/1' -TimeoutSec 20
        return @{ Kind = 'ok'; Code = [int]$r.StatusCode }
    } catch {
        $code = 0
        try { $resp = $_.Exception.Response; if ($resp) { $code = [int]$resp.StatusCode } } catch { }
        if ($code -in 400, 401, 403) { return @{ Kind = 'refused'; Code = $code } }
        if ($code -eq 429 -or $code -ge 500) { return @{ Kind = 'busy'; Code = $code } }
        if ($code -eq 0) { return @{ Kind = 'offline'; Code = 0 } }
        return @{ Kind = 'unknown'; Code = $code }
    }
}

function Save-FreeKey([string]$ProviderId, [string]$Secret) {
    # Only the variable the provider reads; any other name is refused here.
    $p = @($FreeProviders | Where-Object { $_.Id -eq $ProviderId })[0]
    if (-not $p) { return $false }
    Set-UserVar $p.Var $Secret
    Set-Item -LiteralPath ('Env:' + $p.Var) -Value $Secret
    return $true
}

function Get-FreeKeyCount {
    $n = 0
    foreach ($p in $FreeProviders) { if (Get-SavedVar $p.Var) { $n++ } }
    return $n
}

function Get-FreeModelsOn {
    # data\free_models.json (13 Dec 2026) is the copy's own choice: on only with a saved key. Without it, data\offload.json
    # (what "relay offload on" and "relay offload off" write), then config.json decide, as before.
    try {
        $fm = Get-Content -Raw -LiteralPath (Join-Path (Join-Path $Target 'data') 'free_models.json') | ConvertFrom-Json
        if ($fm.on -is [bool]) { return ([bool]$fm.on -and ((Get-FreeKeyCount) -gt 0)) }
    } catch { }
    try {
        $j = Get-Content -Raw -LiteralPath (Join-Path (Join-Path $Target 'data') 'offload.json') | ConvertFrom-Json
        if ($j.enabled -is [bool]) { return [bool]$j.enabled }
    } catch { }
    try { return ((Get-Content -Raw -LiteralPath (Join-Path $Target 'config.json') | ConvertFrom-Json).offload.enabled -eq $true) } catch { return $false }
}

function Read-YesNo([string]$Prompt, [bool]$Default, [string]$Ask = '') {
    # $true or $false; $null when nobody can answer. Enter takes the default. Anything else is asked again, three times, then it is no.
    for ($i = 0; $i -lt 3; $i++) {
        $a = Read-Answer $Prompt $Ask
        if ($null -eq $a) { return $null }
        if ($a -match '^\s*$') { return $Default }
        if ($a -match '^\s*(y|yes)\s*$') { return $true }
        if ($a -match '^\s*(n|no|s|skip)\s*$') { return $false }
        Say 'Please type y or n, or press Enter for the default.'
    }
    return $false
}

function Invoke-FreeKeyEntry($Prov, [string]$Seed = '') {
    # One provider's key. 'ok' (tested and saved), 'kept' (a saved key was kept), 'skipped', or 'bad' (not accepted, or could
    # not be tested: nothing is saved). $Seed is a key from the environment (an unattended run).
    $Secret = $Seed
    $saved = [bool](Get-SavedVar $Prov.Var)
    while ($true) {
        if (-not $Secret) {
            if ($saved) { $ask = '  A ' + $Prov.Label + ' key is already saved. Paste a new one (nothing shows) or press Enter to keep it: ' }
            else { $ask = '  ' + $Prov.Label + ' key (' + $Prov.Where + '). Paste it (nothing shows) or press Enter to skip: ' }
            $Secret = Read-Secret $ask 'freekey' @{ provider = $Prov.Id; label = $Prov.Label; saved = $saved }
            if (-not $Secret) { return $(if ($saved) { 'kept' } else { 'skipped' }) }
            if ($Secret -match '^(s|skip)$') { return 'skipped' }
        }
        Say ('Testing the ' + $Prov.Label + ' key with one tiny free call...')
        $r = Test-FreeKey $Prov.Id $Secret
        if ($r.Kind -eq 'ok') {
            [void](Save-FreeKey $Prov.Id $Secret)
            $Secret = $null
            Say ('The ' + $Prov.Label + ' key works. Saved for Relay as the user environment variable ' + $Prov.Var + ' (not written to any file).')
            return 'ok'
        }
        if ($r.Kind -eq 'refused') {
            Warn ($Prov.Label + ' does not accept this key: it is wrong, cut short or deleted. Nothing was saved.')
            $a = Read-Answer '  Press Enter to paste it again, or type S to skip: ' 'freekey_refused' @{ provider = $Prov.Id; label = $Prov.Label; reason = 'refused' }
            if ($null -eq $a -or $a -match '^\s*s') { return 'bad' }
            $Secret = ''
            continue
        }
        if ($r.Kind -eq 'busy') { Warn ($Prov.Label + ' is busy right now (code ' + $r.Code + ').') }
        elseif ($r.Kind -eq 'offline') { Warn ('Could not reach ' + $Prov.Label + '. Check this PC''s internet connection.') }
        else { Warn ($Prov.Label + ' gave an answer I do not understand (code ' + $r.Code + ').') }
        Warn 'The key was NOT saved, because it could not be tested.'
        # 13 Dec 2026: retry or skip, never a stop. Return tests the same key again.
        $a = Read-Answer '  Press Enter to try again, or type S to skip: ' 'freekey_failed' @{ provider = $Prov.Id; label = $Prov.Label; reason = $r.Kind }
        if ($null -eq $a -or $a -match '^\s*s') {
            Say 'You can add it later in the Relay window (Free models, Set it up).'
            $Secret = $null
            return 'bad'
        }
    }
}

function Invoke-FreeModelsKeys {
    # Asks for the Groq key (an unattended run takes it from the environment only). Returns how many are good (new or
    # kept); their names go to $script:FreeKeyNames (names only, for free-models-apply --providers).
    $good = 0
    $script:FreeKeyNames = @()
    $canAsk = [bool](Test-CanAsk)
    foreach ($p in $FreeProviders) {
        $seed = ''
        if (-not $canAsk) { $seed = [string](Get-SavedVar $p.Var); if (-not $seed) { continue } }
        elseif (-not $SetupUi -and -not (Get-SavedVar $p.Var)) { foreach ($l in $FreeSteps) { Say $l } }
        $res = Invoke-FreeKeyEntry $p $seed
        if ($res -in 'ok', 'kept') { $good++; $script:FreeKeyNames += $p.Id }
    }
    return $good
}

function Invoke-FreeModelsChoice([string]$Switch, [bool]$IsOwner) {
    # The question and the keys. $Switch is '', 'yes' or 'no' (-FreeModels). Returns @{ Choice = 'yes' | 'no'; Keys = n }.
    # Nothing is written and nothing is asked for no.
    if ($Switch -ne 'no') {
        foreach ($l in $FreeWords) { Say $l }
        if ($IsOwner) { Say 'On your own copy, text files from this PC that Claude passes along (inside your working folder only) and plain money amounts (a price, a total) may also be sent. Card, bank and account numbers never are.' }
    }
    $choice = 'no'
    if ($Switch -eq 'yes') { $choice = 'yes' }
    elseif ($Switch -ne 'no') {
        $prompt = $(if ($IsOwner) { '  Set up free models now? (Y/n) ' } else { '  Set up free models now? Type y, or press Enter to skip: ' })
        $a = Read-YesNo $prompt $IsOwner 'free'
        if ($null -eq $a) { Say 'This window cannot ask questions, so free models stay off. You can switch them on any time in the Relay window.' }
        elseif ($a) { $choice = 'yes' }
    }
    if ($choice -ne 'yes') { return @{ Choice = 'no'; Keys = 0 } }
    return @{ Choice = 'yes'; Keys = (Invoke-FreeModelsKeys) }
}

# ---- what is saved about this setup (no secrets): the by-hand steps
function Write-UpdateSeen([string]$Folder) {
    # The build being replaced, so the new one can say "Relay is updated" once (update_notice.py reads this file).
    $seen = Join-Path $Folder 'data\update_seen.json'
    if (Test-Path -LiteralPath $seen) { return }
    try {
        $v = [string](Get-Content -Raw -LiteralPath (Join-Path $Folder 'pack_version.json') | ConvertFrom-Json).version
        if (-not $v) { return }
        New-Item -ItemType Directory -Force -Path (Join-Path $Folder 'data') | Out-Null
        [IO.File]::WriteAllText($seen, (ConvertTo-Json @{ version = $v } -Compress), (New-Object System.Text.UTF8Encoding($false)))
    } catch { }
}
function Read-State {
    # free: the providers of a yes to free models that is not switched on yet (names only; a first install sets it)
    # claudemem: the chosen tier
    $s = @{ extension = ''; profile = ''; free = ''; claudemem = '' }
    try {
        $j = Get-Content -Raw -LiteralPath (Join-Path $Target 'setup-state.json') | ConvertFrom-Json
        foreach ($k in 'extension', 'profile', 'free', 'claudemem') { if ($j.$k) { $s[$k] = [string]$j.$k } }
    } catch { }
    return $s
}
function Write-State($State) {
    if (-not (Test-Path -LiteralPath $Target)) { return }
    try {
        $o = [ordered]@{ extension = [string]$State.extension; profile = [string]$State.profile }
        if ($State.free) { $o.free = [string]$State.free }
        if ($State.claudemem) { $o.claudemem = [string]$State.claudemem }
        [IO.File]::WriteAllText((Join-Path $Target 'setup-state.json'), ($o | ConvertTo-Json), (New-Object System.Text.UTF8Encoding($false)))
    } catch { }
}

# ---- the parts a friend chooses (owner, 10 Dec 2026: "options to choose which one they want and then an option to remove them
# also. Make it simple."). The core (the server, the Relay window, model picking, activation) is always installed. The choice
# is saved in data\parts.json, so an update keeps it; the Relay window adds or removes one part (Relay-Parts.ps1).
# relay_setup.py has the same list (PARTS); a test keeps the two the same.
$RelayParts = @(
    [pscustomobject]@{ Id = 'code'; Name = 'Claude Code'; Plain = 'Relay''s model advice on each message in the Code tab and the terminal' }
    [pscustomobject]@{ Id = 'extras'; Name = 'Helpers for Claude Code'; Plain = 'four small helpers, two skills and some working notes for Claude' }
    [pscustomobject]@{ Id = 'desk'; Name = 'Desktop app chip'; Plain = 'a small Relay button in the Chat tab of the Claude app' }
    [pscustomobject]@{ Id = 'browser'; Name = 'Browser chip'; Plain = 'the Relay chip on claude.ai in Brave or Chrome (you add it to the browser by hand)' }
)
$RelayAgentFiles = @('Explore.md', 'quick-edit.md', 'builder.md', 'architect.md')
$RelaySkillNames = @('app-build-rules', 'refresh-chats')

function New-RelayPartSet([bool]$On) {
    $set = [ordered]@{}
    foreach ($p in $RelayParts) { $set[$p.Id] = $On }
    return $set
}
function ConvertFrom-RelayPartText([string]$Text) {
    # 'all', 'none' or names like 'code,desk' -> every part, on or off. Throws a plain message for a word that is not a part.
    $words = @(([string]$Text).ToLowerInvariant() -split '[\s,;]+' | Where-Object { $_ })
    if ($words.Count -eq 1 -and $words[0] -eq 'all') { return (New-RelayPartSet $true) }
    $set = New-RelayPartSet $false
    if ($words.Count -eq 0 -or ($words.Count -eq 1 -and $words[0] -eq 'none')) { return $set }
    foreach ($w in $words) {
        if (-not $set.Contains($w)) { throw ('"' + $w + '" is not a part. The parts are: ' + (@($RelayParts | ForEach-Object { $_.Id }) -join ', ') + ' (or all, none).') }
        $set[$w] = $true
    }
    return $set
}
function Format-RelayParts($Set) {
    $on = @($RelayParts | Where-Object { $Set[$_.Id] } | ForEach-Object { $_.Id })
    if ($on.Count) { return ($on -join ',') }
    return 'none'
}
function Get-RelayPartsFile { return (Join-Path (Join-Path $Target 'data') 'parts.json') }
function Read-RelayParts {
    # The saved choice, or $null when there is none (an install made before parts existed). A part the file does not
    # name (one added in a later version) counts as chosen.
    try { $j = Get-Content -Raw -LiteralPath (Get-RelayPartsFile) -ErrorAction Stop | ConvertFrom-Json } catch { return $null }
    if (-not $j -or -not $j.parts) { return $null }
    $set = New-RelayPartSet $true
    foreach ($p in $RelayParts) {
        $v = $j.parts.($p.Id)
        if ($null -ne $v) { $set[$p.Id] = [bool]$v }
    }
    return $set
}
function Write-RelayParts($Set) {
    $file = Get-RelayPartsFile
    New-Item -ItemType Directory -Force -Path (Split-Path $file -Parent) | Out-Null
    $parts = [ordered]@{}
    foreach ($p in $RelayParts) { $parts[$p.Id] = [bool]$Set[$p.Id] }
    $o = [ordered]@{ version = 1; platform = 'windows'; parts = $parts }
    $tmp = $file + '.tmp'
    [IO.File]::WriteAllText($tmp, ($o | ConvertTo-Json), (New-Object System.Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $tmp -Destination $file -Force
}
function Get-RelayParts {
    # This run's choice ($RelayPartsNow, set by the installer or Relay-Parts.ps1), else the saved one, else every part:
    # an install made before parts existed had every part, and an update never takes one away.
    if ($RelayPartsNow) { return $RelayPartsNow }
    $saved = Read-RelayParts
    if ($saved) { return $saved }
    return (New-RelayPartSet $true)
}
function Test-RelayPart([string]$Id) { return [bool]((Get-RelayParts)[$Id]) }

function Read-RelayPartsChoice($Current) {
    # The numbered list with the chosen parts ticked. Enter keeps it; numbers switch parts on or off; 'all', 'none' or
    # names set it. Returns the choice, or $null when this window cannot ask (the caller keeps $Current).
    $set = [ordered]@{}
    foreach ($k in $Current.Keys) { $set[$k] = [bool]$Current[$k] }
    for ($round = 0; $round -lt 8; $round++) {
        $n = 0
        foreach ($p in $RelayParts) { $n++; Say ('  ' + $n + '. [' + $(if ($set[$p.Id]) { 'x' } else { ' ' }) + '] ' + $p.Name + ': ' + $p.Plain) }
        $rows = @($RelayParts | ForEach-Object { [ordered]@{ id = $_.Id; name = $_.Name; plain = $_.Plain; on = [bool]$set[$_.Id] } })
        $a = Read-Answer '  Press Enter to keep these, or type numbers to switch parts on or off (for example: 2 4): ' 'parts' @{ parts = $rows } 'text'
        if ($null -eq $a) { return $null }
        $words = @(([string]$a).ToLowerInvariant() -split '[\s,;]+' | Where-Object { $_ })
        if (-not $words.Count) { return $set }
        if (-not @($words | Where-Object { $_ -notmatch '^\d{1,3}$' }).Count) {
            $bad = @($words | Where-Object { [int]$_ -lt 1 -or [int]$_ -gt $RelayParts.Count })
            if ($bad.Count) { Say ('There is no part ' + $bad[0] + '. Type a number from 1 to ' + $RelayParts.Count + '.'); continue }
            foreach ($w in $words) { $id = $RelayParts[[int]$w - 1].Id; $set[$id] = -not $set[$id] }
        } else {
            try { $set = ConvertFrom-RelayPartText $a } catch { Say $_.Exception.Message; continue }
        }
        Say 'Now:'
    }
    return $set
}

# ---- shortcuts (shared by the installer and Relay-Parts.ps1). Every shortcut Relay makes carries its icon (rule 228).
function New-StartupShortcut([string]$Path, [string]$Role, [string]$Description) {
    # $Role as in Get-RelayLaunch. The shortcut runs pythonw.exe or powershell.exe itself (never a .vbs); one made by an
    # older install (wscript + a .vbs) is overwritten at the same path.
    $l = Get-RelayLaunch $Role
    $lnk = Get-RelayLink $Path
    $lnk.TargetPath = $l.Exe
    $lnk.Arguments = $l.Arguments
    $lnk.WorkingDirectory = $l.Dir
    $lnk.Description = $Description
    $lnk.WindowStyle = 7
    $ico = Join-Path $Target 'app\relay.ico'
    if (Test-Path -LiteralPath $ico) { $lnk.IconLocation = $ico }
    try { $lnk.Save() } catch { Warn ('Your antivirus or PC blocked a start-up shortcut (' + (Split-Path -Leaf $Path) + '). Relay is still installed.') }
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

# ---- adding and removing one part. $Py is Find-Python's answer. Each says what it did and returns $true when the part
# is fully added or removed. Removing touches only what Relay added: the same helper (relay_setup.py) that added an
# entry to a Claude Code file takes it out again, and a helper file is deleted only while it is still Relay's copy.
function Get-RelayHelper { return (Join-Path $Here 'relay_setup.py') }
function Get-RelayExtras {
    # The pack's Extras folder while installing, else the copy the installer keeps in the install folder.
    foreach ($d in (Join-Path $Here 'Extras'), (Join-Path $Target 'Extras')) { if (Test-Path -LiteralPath $d) { return $d } }
    return $null
}
function Get-FileSha([string]$Path) {
    try { return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant() } catch { return '' }
}
function Read-ExtrasRecord {
    # extras_added.json: each helper file Relay put in .claude (agents\..., skills\...) and its fingerprint then.
    $rec = @{}
    try {
        $j = Get-Content -Raw -LiteralPath (Join-Path $Target 'extras_added.json') -ErrorAction Stop | ConvertFrom-Json
        foreach ($p in $j.files.PSObject.Properties) { $rec[$p.Name] = [string]$p.Value }
    } catch { }
    return $rec
}
function Write-ExtrasRecord($Rec) {
    $file = Join-Path $Target 'extras_added.json'
    if (-not $Rec.Count) { Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue; return }
    $files = [ordered]@{}
    foreach ($k in @($Rec.Keys | Sort-Object)) { $files[$k] = $Rec[$k] }
    [IO.File]::WriteAllText($file, ([ordered]@{ files = $files } | ConvertTo-Json), (New-Object System.Text.UTF8Encoding($false)))
}

function Add-RelayCode($Py) {
    $helper = Get-RelayHelper
    New-Item -ItemType Directory -Force -Path $ClaudeDir | Out-Null
    $settings = Join-Path $ClaudeDir 'settings.json'
    $out = & $Py.Exe -I $helper settings-add --settings $settings --python $Py.Exe --relay $Target --backup
    $rc = $LASTEXITCODE
    foreach ($l in @($out)) { Now $l }
    if ($rc -ne 0) { Warn 'settings.json was not changed. Fix the problem above and run this installer again.' }
    $out = & $Py.Exe -I $helper mcp-add --file (Join-Path $ProfileDir '.claude.json') --python $Py.Exe --relay $Target
    $rc2 = $LASTEXITCODE
    foreach ($l in @($out)) { Now $l }
    if ($rc2 -ne 0) { Warn '.claude.json was not changed. Fix the problem above and run this installer again.' }
    # Terminal (4 Dec 2026): Relay's status line for the `claude` command, only where there is none (yours is kept).
    if ($env:RELAY_NO_STATUSLINE -ne '1') {
        foreach ($l in @(& $Py.Exe -I $helper statusline-add --settings $settings --python $Py.Exe --relay $Target)) { Now ($l -replace '^STATUSLINE:', 'Status line:') }
    }
    return ($rc -eq 0 -and $rc2 -eq 0)
}
function Remove-RelayCode($Py) {
    $helper = Get-RelayHelper
    $settings = Join-Path $ClaudeDir 'settings.json'
    foreach ($l in @(& $Py.Exe -I $helper statusline-remove --settings $settings --relay $Target)) { Say $l }
    $out = & $Py.Exe -I $helper settings-remove --settings $settings --relay $Target
    $rc = $LASTEXITCODE
    foreach ($l in @($out)) { Say $l }
    if ($rc -ne 0) { Warn 'settings.json was not changed. Remove the Relay hook entries in it by hand.' }
    $out = & $Py.Exe -I $helper mcp-remove --file (Join-Path $ProfileDir '.claude.json') --relay $Target
    $rc2 = $LASTEXITCODE
    foreach ($l in @($out)) { Say $l }
    if ($rc2 -ne 0) { Warn 'Remove "relay" under mcpServers in .claude.json by hand.' }
    return ($rc -eq 0 -and $rc2 -eq 0)
}

function Add-RelayAgents {
    $src = Get-RelayExtras
    if (-not $src) { Warn 'The helper files were not found next to the setup, so no agent was added.'; return $false }
    $dest = Join-Path $ClaudeDir 'agents'
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    $rec = Read-ExtrasRecord
    foreach ($a in $RelayAgentFiles) {
        $d = Join-Path $dest $a
        $key = 'agents/' + $a
        if ((Test-Path -LiteralPath $d) -and $rec.ContainsKey($key) -and $rec[$key] -eq (Get-FileSha $d)) { Say "$a : already installed" }
        elseif (Test-Path -LiteralPath $d) { Say "$a : you already have one, kept yours" }
        else { Copy-Item -LiteralPath (Join-Path $src ('agents\' + $a)) -Destination $d; $rec[$key] = Get-FileSha $d; Now "$a : installed" }
    }
    Write-ExtrasRecord $rec
    Say 'Explore and quick-edit run on Haiku, builder on Sonnet, architect on Opus.'
    return $true
}
function Add-RelayClaudeMd($Py) {
    $src = Get-RelayExtras
    if (-not $src) { Warn 'Relay''s rules text was not found next to the setup, so CLAUDE.md was not changed.'; return $false }
    $out = & $Py.Exe -I (Get-RelayHelper) claude-md-add --file (Join-Path $ClaudeDir 'CLAUDE.md') --section (Join-Path $src 'claude-md-section.md')
    $rc = $LASTEXITCODE
    foreach ($l in @($out)) { Now $l }
    return ($rc -eq 0)
}
function Add-RelaySkills {
    $src = Get-RelayExtras
    if (-not $src) { Warn 'The skill files were not found next to the setup, so no skill was added.'; return $false }
    $about = @{
        'app-build-rules' = 'It keeps RULES.md, PROGRESS.md and LOG.md up to date in each project so a new chat loses nothing.'
        'refresh-chats'   = 'In the desktop app, Code tab, say "refresh my pinned chats": you pick which chats start again fresh and which are unpinned.'
    }
    $rec = Read-ExtrasRecord
    foreach ($name in $RelaySkillNames) {
        $skillDest = Join-Path $ClaudeDir ('skills\' + $name)
        if (Test-Path -LiteralPath $skillDest) {
            if (@($rec.Keys | Where-Object { $_ -like ('skills/' + $name + '/*') }).Count) { Say ($name + ': already installed.') }
            else { Say ($name + ': you already have a skill with that name, kept yours.') }
            continue
        }
        New-Item -ItemType Directory -Force -Path (Split-Path $skillDest -Parent) | Out-Null
        Copy-Item -LiteralPath (Join-Path $src ('skills\' + $name)) -Destination $skillDest -Recurse
        $root = (Get-Item -LiteralPath $skillDest).FullName.TrimEnd('\')
        foreach ($f in @(Get-ChildItem -LiteralPath $skillDest -Recurse -File -Force)) {
            $rec['skills/' + $name + '/' + $f.FullName.Substring($root.Length + 1).Replace('\', '/')] = Get-FileSha $f.FullName
        }
        Now ($name + ': installed. ' + $about[$name])
    }
    Write-ExtrasRecord $rec
    return $true
}
function Remove-RelayExtras($Py) {
    # Relay's block in CLAUDE.md, then each agent and skill file Relay added. A file that is no longer Relay's copy (you
    # changed it, or it was yours before) stays, and is named.
    $ok = $true
    if ($Py) {
        $out = & $Py.Exe -I (Get-RelayHelper) claude-md-remove --file (Join-Path $ClaudeDir 'CLAUDE.md')
        if ($LASTEXITCODE -ne 0) { $ok = $false }
        foreach ($l in @($out)) { Say $l }
    } else {
        Warn 'Python was not found, so Relay''s block in CLAUDE.md stays. Delete the lines between the relay-pack markers by hand.'
        $ok = $false
    }
    $rec = Read-ExtrasRecord
    $src = Get-RelayExtras
    $names = [ordered]@{}
    foreach ($k in @($rec.Keys)) { $names[$k] = $true }
    foreach ($a in $RelayAgentFiles) { $names['agents/' + $a] = $true }
    if ($src) {
        foreach ($s in $RelaySkillNames) {
            $sd = Join-Path $src ('skills\' + $s)
            if (-not (Test-Path -LiteralPath $sd)) { continue }
            $root = (Get-Item -LiteralPath $sd).FullName.TrimEnd('\')
            foreach ($f in @(Get-ChildItem -LiteralPath $sd -Recurse -File -Force)) { $names['skills/' + $s + '/' + $f.FullName.Substring($root.Length + 1).Replace('\', '/')] = $true }
        }
    }
    $removed = 0
    $kept = @()
    foreach ($k in @($names.Keys)) {
        $path = Join-Path $ClaudeDir ($k.Replace('/', '\'))
        if (-not (Test-Path -LiteralPath $path)) { continue }
        $h = Get-FileSha $path
        $ours = ($rec.ContainsKey($k) -and $rec[$k] -eq $h)
        if (-not $ours -and $src) {
            $orig = Join-Path $src ($k.Replace('/', '\'))
            if (Test-Path -LiteralPath $orig) { $ours = ((Get-FileSha $orig) -eq $h) }
        }
        if ($ours) {
            try { Remove-Item -LiteralPath $path -Force; $removed++ } catch { $kept += $path; $ok = $false }
        } else { $kept += $path }
    }
    foreach ($s in $RelaySkillNames) {
        # the skill folders, once empty (never one that still holds a file)
        $sd = Join-Path $ClaudeDir ('skills\' + $s)
        if (-not (Test-Path -LiteralPath $sd)) { continue }
        $dirs = @(Get-ChildItem -LiteralPath $sd -Recurse -Directory -Force | Sort-Object { $_.FullName.Length } -Descending) + @(Get-Item -LiteralPath $sd)
        foreach ($d in $dirs) { if (-not @(Get-ChildItem -LiteralPath $d.FullName -Force).Count) { Remove-Item -LiteralPath $d.FullName -Force -ErrorAction SilentlyContinue } }
    }
    Write-ExtrasRecord @{}
    Say ('Removed ' + $removed + ' helper file(s) that Relay had added (agents and skills).')
    foreach ($p in $kept) { Say ('Kept ' + $p + ': it is not the copy Relay added (yours, or changed). Delete it yourself if you do not want it.') }
    return $ok
}

function Stop-RelayDeskHelper {
    # Only the desk helper that runs from this install folder.
    if ($FakeBin) { Write-Action 'STOP deskhelper'; return 0 }
    $needle = Join-Path $Target 'deskhelper\DeskHelper.ps1'
    $found = 0
    foreach ($p in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
        if (-not $p.CommandLine -or $p.ProcessId -eq $PID) { continue }
        if ($p.Name -match '^powershell\.exe$' -and $p.CommandLine.IndexOf($needle, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
            try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; $found++ } catch { }
        }
    }
    return $found
}
function Add-RelayDesk([bool]$Start) {
    New-Item -ItemType Directory -Force -Path $StartupDir | Out-Null
    New-StartupShortcut (Join-Path $StartupDir 'Relay Desk Helper.lnk') 'desk' 'Relay desk helper (click only, hidden)'
    Say 'Created "Relay Desk Helper" in your Startup folder. It only suggests; it never switches a model without your click.'
    $ok = $true
    foreach ($spec in @(Get-RelayTaskSpecs | Where-Object { $_.Id -eq 'task_desk' })) {
        try { Register-RelayStartTask $spec.Name $spec.Role $spec.Description; Say 'The desk helper now starts as soon as you sign in to Windows.' }
        catch { Warn ('Could not add the sign-in task "' + $spec.Name + '" (' + $_.Exception.Message + '). The desk helper still starts from the Startup folder, a minute or two later.') }
    }
    if ($Start) { Start-Hidden 'desk'; Say 'Started the desk helper.' }
    return $ok
}
function Remove-RelayDesk {
    $ok = $true
    $n = Stop-RelayDeskHelper
    if ($n) { Say 'Stopped the desk helper.' }
    $lnk = Join-Path $StartupDir 'Relay Desk Helper.lnk'
    if ((Test-Path -LiteralPath $lnk) -and (Test-OwnShortcut $lnk $Target)) {
        try { Remove-Item -LiteralPath $lnk -Force; Say 'Removed "Relay Desk Helper" from your Startup folder.' } catch { $ok = $false; Warn 'Could not remove "Relay Desk Helper" from your Startup folder. You can delete it yourself.' }
    }
    if ($DeskTaskName -and (Get-Command Get-ScheduledTask -ErrorAction SilentlyContinue)) {
        if ((Get-RelayTaskState $DeskTaskName 'desk') -in 'ok', 'off', 'old') {
            try { Unregister-ScheduledTask -TaskName $DeskTaskName -Confirm:$false -ErrorAction Stop; Say ('Removed the sign-in task "' + $DeskTaskName + '".') }
            catch { $ok = $false; Warn ('Could not remove the sign-in task "' + $DeskTaskName + '". You can delete it in Task Scheduler.') }
        }
    }
    return $ok
}
function Show-BrowserRemoveSteps {
    Say 'A browser extension can only be removed in the browser:'
    Say '  1. Open brave://extensions (or chrome://extensions).'
    Say '  2. On the "Relay model picker" card, click Remove.'
}

function Invoke-RelayPart([string]$Action, [string]$Id, $Py, [bool]$Start = $true) {
    # One part added or removed now. The caller saves the new choice. Returns $true when it was done in full.
    $needsPy = $Id -in 'code', 'extras'
    if ($needsPy -and -not $Py) { Warn 'Python was not found, so this part cannot be changed now.'; return $false }
    if ($Action -eq 'add') {
        switch ($Id) {
            'code'    { return (Add-RelayCode $Py) }
            'extras'  { $a = Add-RelayAgents; $b = Add-RelayClaudeMd $Py; $c = Add-RelaySkills; return ($a -and $b -and $c) }
            'desk'    { return (Add-RelayDesk $Start) }
            'browser' { Say ('To finish it, load the extension in your browser: open "Check Relay" in the Start menu and say Y to the browser extension steps. The folder is ' + (Join-Path $Target 'ext') + '.'); return $true }
        }
    } else {
        switch ($Id) {
            'code'    { return (Remove-RelayCode $Py) }
            'extras'  { return (Remove-RelayExtras $Py) }
            'desk'    { return (Remove-RelayDesk) }
            'browser' { Show-BrowserRemoveSteps; return $true }
        }
    }
    return $false
}

function Get-ServerPort {
    $port = 8765
    try { $port = [int]((Get-Content -Raw -LiteralPath (Join-Path $Target 'config.json') | ConvertFrom-Json).server.port) } catch { }
    return $port
}
function Get-InstallId {
    # The same as INSTALL_ID in server.py.
    $hash = [Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($Target.TrimEnd('\').ToLowerInvariant()))
    return -join ($hash[0..7] | ForEach-Object { $_.ToString('x2') })
}
function Test-ServerUp([int]$Port, [int]$Seconds = 0) {
    # True only when this install's own server answers. $script:PortNote says who else holds the port.
    $script:PortNote = ''
    $end = (Get-Date).AddSeconds($Seconds)
    do {
        try {
            $r = Invoke-WebRequest -UseBasicParsing -Uri ("http://127.0.0.1:$Port/api/pause") -TimeoutSec 2
            if ($r.StatusCode -eq 200) {
                $who = $null
                try { $who = ($r.Content | ConvertFrom-Json).install } catch { }
                if ($who -eq (Get-InstallId)) { return $true }
                $script:PortNote = $(if ($who) { 'Another user on this PC is running Relay. Ask them to sign out of Windows (not just lock), then press Try again.' }
                    else { "Another program on this PC is using the door Relay needs ($Port). Press Copy details and " + (Get-Inviter 'send them to the person who invited you.' 'paste them into a chat with Claude.') })
            }
        } catch { }
        if ($Seconds -gt 0) { Start-Sleep -Milliseconds 500 }
    } while ((Get-Date) -lt $end)
    return $false
}
function Test-ExtensionSeen([double]$Since = 0) {
    # Relay's server notes every pick it gives a chip (data\shown_picks.json: a hash, never text). A row from the
    # browser extension at or after $Since means the extension is loaded and talking to Relay.
    try {
        $rows = Get-Content -Raw -LiteralPath (Join-Path $Target 'data\shown_picks.json') | ConvertFrom-Json   # no @(): it would nest the list
        foreach ($r in $rows) { if ($r.surface -eq 'extension' -and [double]$r.ts -ge $Since) { return $true } }
    } catch { }
    # 13 Dec 2026: any browser install that said hello (data\ext_installs.json, written by ext_installs.py) counts too
    try {
        $j = Get-Content -Raw -LiteralPath (Join-Path $Target 'data\ext_installs.json') | ConvertFrom-Json
        foreach ($r in @($j.installs)) { if ([double]$r.ts -ge $Since) { return $true } }
    } catch { }
    return $false
}

# ---- the browsers and their profiles (13 Dec 2026). browsers.py (in Relay's folder) finds each Chromium browser and its profiles
# (read only, from the browser's own Local State) and says which profile Relay saw its extension in. A browser cannot take an
# unpacked extension silently, so "Add" only copies the folder's path, starts that browser on that profile with its extensions page
# open and lets Relay name the first hello from it. Profile names can be a person's name: they are shown here only, never sent.
function Get-BrowserRows {
    # The rows of `browsers.py list --json` (id, name, page, profiles[folder, name, state], other), or nothing.
    $bp = Join-Path $Target 'browsers.py'
    if (-not (Test-Path -LiteralPath $bp)) { return @() }
    if ($FakeBin -and -not $env:RELAY_BROWSERS_FAKE) { return @() }      # a test run never looks at the real browsers
    if ($IsThrowaway -and -not $env:RELAY_BROWSERS_FAKE) { return @() }  # nor does an install into a throwaway profile (no fake tools set)
    $py = Find-Python
    if (-not $py) { return @() }
    $oldEnc = $null
    try {
        try { $oldEnc = [Console]::OutputEncoding; [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { $oldEnc = $null }
        $out = & $py.Exe -I $bp list --json --relay $Target 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return @() }
        return @((($out -join '') | ConvertFrom-Json))
    } catch { return @() }
    finally { if ($oldEnc) { try { [Console]::OutputEncoding = $oldEnc } catch { } } }
}
function Get-BrowserLabel($B, $P) {
    if (@($B.profiles).Count -gt 1 -or [string]$P.name -ne 'Default') { return ([string]$B.name + ' - ' + [string]$P.name) }
    return [string]$B.name
}
function Invoke-BrowserAdd($B, $P) {
    # Copies the extension folder's path and opens that browser profile's extensions page. Returns $true when it opened.
    $py = Find-Python
    if (-not $py) { Warn 'Python was not found, so the browser could not be opened.'; return $false }
    $oldEnc = $null
    try {
        try { $oldEnc = [Console]::OutputEncoding; [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { $oldEnc = $null }
        $out = & $py.Exe -I (Join-Path $Target 'browsers.py') add ([string]$B.id) ([string]$P.folder) --relay $Target 2>$null
        $res = (($out -join '') | ConvertFrom-Json)
    } catch { Warn 'The browser could not be opened.'; return $false }
    finally { if ($oldEnc) { try { [Console]::OutputEncoding = $oldEnc } catch { } } }
    if (-not $res.ok) { Warn ([string]$res.why); return $false }
    if ($res.copied) { Say ('Copied to the clipboard: ' + $res.path) } else { Say ('The folder is: ' + $res.path) }
    foreach ($l in @($res.steps)) { Say ([string]$l) }
    Say 'Leave "Developer mode" ON. If it is switched off, the browser switches the extension off.'
    return $true
}
function Wait-BrowserSeen([string]$BrowserId, [string]$Folder, [int]$Seconds) {
    # Polls until Relay saw that browser profile's extension. $true when it did.
    $end = (Get-Date).AddSeconds($Seconds)
    do {
        foreach ($b in @(Get-BrowserRows)) {
            if ($b.id -ne $BrowserId) { continue }
            foreach ($p in @($b.profiles)) { if ($p.folder -eq $Folder -and $p.state -eq 'seen') { return $true } }
        }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $end)
    return $false
}
function Invoke-BrowserSteps($Rows, $State) {
    # One browser profile after another, each skippable (n = not this one, s = stop asking). Returns $true when it ran.
    $any = $false
    foreach ($b in @($Rows)) {
        foreach ($p in @($b.profiles)) {
            if ($p.state -eq 'seen') { Say ((Get-BrowserLabel $b $p) + ': Relay already saw the extension working. Skipped.'); $State.extension = 'seen'; continue }
            $about = @{ browser = [string]$b.name; profile = [string]$p.name; label = (Get-BrowserLabel $b $p); folder = (Join-Path $Target 'ext') }
            $a = Read-Answer ('  Add Relay to ' + (Get-BrowserLabel $b $p) + '? (Y/n, S = skip the rest) ') 'browser_offer' $about
            if ($null -eq $a -or $a -match '^\s*s') { return $any }
            if ($a -match '^\s*n') { continue }
            $any = $true
            Say 'This one is done by you, in that browser. About 2 minutes.'
            if (-not (Invoke-BrowserAdd $b $p)) { continue }
            # Enter goes on. s (stop asking) or l (later) leaves it at once: what the window's "Skip for now" sends.
            $card = Read-Answer '  Press Enter when the card "Relay model picker" is there: ' 'browser_card' $about 'enter'
            if ($null -eq $card -or $card -match '^\s*s') { return $any }        # a closed input is never Enter
            if ($card -match '^\s*l') { continue }
            if (Wait-BrowserSeen ([string]$b.id) ([string]$p.folder) 20) { $State.extension = 'seen'; Say ((Get-BrowserLabel $b $p) + ': Relay saw the extension work.') }
            else { Say ((Get-BrowserLabel $b $p) + ': Relay did not hear from it yet. If the card is there, open https://claude.ai once; Check Relay shows it later.') }
        }
    }
    return $any
}

# ---- the two steps only you can do
function Invoke-ExtensionStep([bool]$ServerUp, [double]$Since, $State) {
    $extDir = Join-Path $Target 'ext'
    if ($State.extension -in 'seen', 'done') { Say 'Done earlier. Skipped.'; return }
    Say 'The extension may open claude.ai and chatgpt.com. chatgpt.com is used only when you click Humanize.'
    if (Test-ExtensionSeen 0) { $State.extension = 'seen'; Say 'Relay already saw the extension working. Skipped.'; return }
    if (-not (Test-CanAsk)) {
        Say ('This window cannot wait for you, so the extension is left for later. Folder to load: ' + $extDir)
        $State.extension = 'later'; return
    }
    # 13 Dec 2026: every Chromium browser found, and each profile of it, one after another (each skippable). With none found
    # (or no browsers.py) the old by-hand steps below run as before.
    $rows = @(Get-BrowserRows)
    if ($rows.Count) {
        Say ('Relay found ' + $rows.Count + ' browser' + $(if ($rows.Count -gt 1) { 's' } else { '' }) + ' on this PC. You can add the extension to each profile you use, and skip any.')
        $ran = Invoke-BrowserSteps $rows $State
        if ($State.extension -eq 'seen') { return }
        if ($ran) { $State.extension = 'later'; Say 'Left for later. Check Relay in the Start menu or the Browsers card in the Relay window shows what is missing.'; return }
        $State.extension = 'later'; Say 'Nothing was added. You can add a browser any time in the Relay window (Browsers).'; return
    }
    Invoke-ExtensionStepManual $ServerUp $Since $State
}
function Invoke-ExtensionStepManual([bool]$ServerUp, [double]$Since, $State) {
    $extDir = Join-Path $Target 'ext'
    Say 'This one is done by you, in your browser. About 2 minutes. I wait for you after each part.'
    Say 'First I will copy the extension folder''s path to the clipboard (this replaces whatever you copied before) and open the folder.'
    $about = @{ folder = $extDir; server = [bool]$ServerUp }
    $a = Read-Answer '  Press Enter to continue: ' 'ext_intro' $about 'enter'
    if ($null -eq $a -or $a -match '^\s*[sl]') { $State.extension = 'later'; Say 'Left for later. Check Relay in the Start menu shows the steps again.'; return }
    $copied = Copy-ToClipboard $extDir
    $null = Open-Thing 'explorer.exe' ('"' + $extDir + '"')
    if ($copied) { Say ('Copied to the clipboard: ' + $extDir) } else { Say ('The folder is: ' + $extDir) }
    Say 'Now, in Brave (Chrome works the same):'
    Say '  1. Click the address bar at the top, type  brave://extensions  and press Enter. (Chrome: chrome://extensions)'
    Say '  2. At the top right, switch "Developer mode" ON. Leave it ON: if it is switched off, so is the extension.'
    Say '  3. Click "Load unpacked" (top left).'
    Say '  4. In the window that opens, click the address bar at its top, press Ctrl+V to paste the path, press Enter,'
    Say '     then click "Select Folder".'
    Say ('  5. A card called "Relay model picker" appears, switched on. If it shows an error, ' + (Get-Inviter 'tell the person who invited you.' 'ask Claude on claude.ai what to do.'))
    Say 'Do not delete that folder later: the browser reads the extension from it.'
    $a = Read-Answer '  Press Enter when the card "Relay model picker" is there: ' 'ext_card' $about 'enter'
    if ($null -eq $a -or $a -match '^\s*[sl]') { $State.extension = 'later'; Say 'Left for later. Check Relay in the Start menu shows the steps again.'; return }
    $wait = $(if ($FakeBin -and $env:RELAY_TEST_WAIT) { [int]$env:RELAY_TEST_WAIT } else { 45 })
    while ($true) {
        if ($ServerUp) {
            Say ('Now open https://claude.ai, start a new chat and type a few words (do not send them). I look for Relay''s chip for up to ' + $wait + ' seconds...')
            $end = (Get-Date).AddSeconds($wait)
            do {
                if (Test-ExtensionSeen $Since) { $State.extension = 'seen'; Say 'Relay saw the extension work.'; return }
                Start-Sleep -Seconds 1
            } while ((Get-Date) -lt $end)
            $a = Read-Answer '  I did not see it yet. Press Enter to look again, type D if the chip shows for you, or L to do it later: ' 'ext_look' $about
        } else {
            $a = Read-Answer '  Does a small Relay chip show next to the message box on claude.ai? Type D for done, or L for later: ' 'ext_look' $about
        }
        if ($null -eq $a -or $a -match '^\s*l') { $State.extension = 'later'; Say 'Left for later. Check Relay in the Start menu shows the steps again.'; return }
        if ($a -match '^\s*d') { $State.extension = 'done'; Say 'Noted as done.'; return }
        if (-not $ServerUp) { continue }
    }
}

function Test-ProfileSeen([double]$Since = 0) {
    # The browser extension reads the Claude profile on claude.ai and tells Relay's server one word (data\profile_check.json):
    # 'match' (Relay's text is there word for word) or 'old' (a Relay text that is not this one). '' = nothing seen.
    try {
        $r = Get-Content -Raw -LiteralPath (Join-Path $Target 'data\profile_check.json') | ConvertFrom-Json
        if ($r.state -in 'match', 'old' -and [double]$r.ts -ge $Since) { return [string]$r.state }
    } catch { }
    return ''
}

function Wait-ProfileSeen([double]$Since) {
    # Only when the extension is known to work: it looks again every 15 seconds while the Settings page is open.
    if (-not (Test-ExtensionSeen 0)) { return $false }
    $wait = $(if ($FakeBin -and $env:RELAY_TEST_WAIT) { [int]$env:RELAY_TEST_WAIT } else { 40 })
    Say ('Looking for the text in your Claude profile for up to ' + $wait + ' seconds (keep the Claude Settings page open)...')
    $end = (Get-Date).AddSeconds($wait)
    do {
        if ((Test-ProfileSeen $Since) -eq 'match') { return $true }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $end)
    return $false
}

function Invoke-ProfileStep($State) {
    $chatText = Join-Path $Target 'Chat-Tab-Instructions.txt'
    $stepStart = [double][DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - 2
    $seen = Test-ProfileSeen
    if ($seen -eq 'match') { $State.profile = 'seen'; Say 'Relay found its text already in your Claude profile. Skipped.'; return }
    if ($State.profile -in 'done', 'seen' -and $seen -ne 'old') { Say 'Done earlier. Skipped.'; return }
    if (-not (Test-Path -LiteralPath $chatText)) { Warn 'The Profile text file is missing from the Relay folder.'; $State.profile = 'later'; return }
    if (-not (Test-CanAsk)) {
        Say ('This window cannot wait for you, so the Profile text is left for later. It is in: ' + $chatText)
        $State.profile = 'later'; return
    }
    Say 'This one is done by you, in the Claude page. About 1 minute. It makes the Chat tab and claude.ai use Relay''s advice.'
    if ($seen -eq 'old') { Say 'Your Claude profile has an older Relay text. The steps below replace it with the new one.' }
    Say 'I will copy a short text to the clipboard. This replaces what you copied before (the folder path is not needed any more).'
    $words = [string](Get-Content -Raw -Encoding UTF8 -LiteralPath $chatText)
    $about = @{ copied = $false; opened = $false; old = ($seen -eq 'old'); text = $words }
    $a = Read-Answer '  Press Enter to continue: ' 'profile_intro' $about 'enter'
    if ($null -eq $a -or $a -match '^\s*[sl]') { $State.profile = 'later'; Say ('Left for later. The text is saved in ' + $chatText); return }
    $copied = Copy-ToClipboard $words
    $opened = Open-Thing 'https://claude.ai/settings/profile'
    if ($copied) { Say 'The Relay text is now in the clipboard.' }
    else {
        Warn ('Could not copy it. Select the text below with the mouse, copy it, or open this file: ' + $chatText)
        Write-Host ''
        Get-Content -LiteralPath $chatText | ForEach-Object { Write-Host ('    ' + $_) }
        Write-Host ''
    }
    if ($opened) { Say 'The page https://claude.ai/settings/profile opened in your browser.' }
    else { Say 'Open https://claude.ai/settings/profile in your browser (or open Claude, then Settings).' }
    Say 'In that page:'
    Say '  1. Sign in if it asks.'
    Say '  2. Click inside the box at Settings, "Your Claude", "Instructions" (older layout: Settings, "Account", "Instructions for Claude").'
    if ($seen -eq 'old') { Say '  3. Select the old Relay lines (they start with "Model advice (Relay):") and press Ctrl+V to paste over them.' }
    else { Say '  3. Press Ctrl+V to paste. If the box already has your own text, click at its end first so yours stays.' }
    Say '  4. Press "Save".'
    $about.copied = [bool]$copied
    $about.opened = [bool]$opened
    $a = Read-Answer '  Type D when you have saved it, or L to do it later: ' 'profile_saved' $about
    if ($null -ne $a -and $a -match '^\s*d') {
        if (Wait-ProfileSeen $stepStart) { $State.profile = 'seen'; Say 'Relay saw the text in your Claude profile. Done.' }
        else { $State.profile = 'done'; Say 'Noted as done. Relay has not seen it yet; it looks whenever claude.ai is open with the Relay extension.' }
    }
    else { $State.profile = 'later'; Say ('Left for later. The text is saved in ' + $chatText) }
}

# ---- the sign-in tasks (Windows runs Startup shortcuts last, minutes after sign-in; a task starts at once)
# One code path makes every one of them: the server's, the desk helper's and the game watcher's. The Startup shortcuts stay
# as the fallback; a second copy never runs (the server's port, the desk helper's and the watcher's mutex).
function Register-RelayStartTask([string]$Name, [string]$Role, [string]$Description = 'Starts the Relay server (hidden) when you sign in to Windows.') {
    # A per-user task needs no administrator rights. -Force replaces the one an earlier install made, so an update turns a
    # task that ran wscript and a .vbs into one that runs pythonw.exe directly (no VBScript needed).
    $l = Get-RelayLaunch $Role
    if (-not $l) { throw ('Relay has no part called ' + $Role + ' installed.') }
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $a = New-ScheduledTaskAction -Execute $l.Exe -Argument $l.Arguments -WorkingDirectory $l.Dir
    $t = New-ScheduledTaskTrigger -AtLogOn -User $me
    $s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
    $p = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $Name -Description $Description -Action $a -Trigger $t -Settings $s -Principal $p -Force | Out-Null
}

function Get-RelayTaskSpecs {
    # The sign-in tasks this run is about. A task whose name is empty (a throwaway run) is left out. The game watcher is
    # not in the pack: it has a task only where its gamewatch.py is in the install folder.
    $specs = @()
    if ($TaskName) {
        $specs += [pscustomobject]@{ Id = 'task_server'; Name = $TaskName; Role = 'server'
            Label = 'Relay server starts at sign-in'; Description = 'Starts the Relay server (hidden) when you sign in to Windows.' }
    }
    if ($DeskTaskName -and (Test-RelayPart 'desk')) {      # only while the desktop app chip is one of the chosen parts
        $specs += [pscustomobject]@{ Id = 'task_desk'; Name = $DeskTaskName; Role = 'desk'
            Label = 'Desk helper starts at sign-in'; Description = 'Starts the Relay desk helper (hidden, click only) when you sign in to Windows.' }
    }
    if ($WatchTaskName -and (Get-RelayLaunch 'watch')) {
        $specs += [pscustomobject]@{ Id = 'task_watch'; Name = $WatchTaskName; Role = 'watch'
            Label = 'Game watcher starts at sign-in'; Description = 'Starts the Relay game watcher (hidden) when you sign in to Windows.' }
    }
    return $specs     # callers wrap it in @()
}

function Get-RelayTaskState([string]$Name, [string]$Role) {
    # 'ok' (there, starts this Relay's part directly, not switched off), 'off' (there but disabled), 'old' (made by an
    # older install: it runs wscript and a .vbs from this folder, which a Windows without VBScript cannot start; setup
    # and Check Relay replace it), 'other' (the name is used for something else), 'missing', or 'unavailable' (this
    # Windows has no Task Scheduler commands).
    if (-not (Get-Command Get-ScheduledTask -ErrorAction SilentlyContinue)) { return 'unavailable' }
    try { $t = Get-ScheduledTask -TaskName $Name -ErrorAction Stop } catch { return 'missing' }
    $l = Get-RelayLaunch $Role
    $folder = $Target.TrimEnd('\') + '\'
    $ours = @($t.Actions | Where-Object { $l -and $_.Arguments -and $_.Arguments.IndexOf($l.Marker, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
    if (-not $ours.Count) {
        $older = @($t.Actions | Where-Object { $_.Arguments -and $_.Arguments -match '\.vbs' -and $_.Arguments.IndexOf($folder, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
        if ($older.Count) { return 'old' }
        return 'other'
    }
    if (@($ours | Where-Object { Test-ProgramGone $_.Execute }).Count) { return 'gone' }
    if ([string]$t.State -eq 'Disabled') { return 'off' }
    return 'ok'
}

function Test-ProgramGone([string]$Path) {
    # A full path to a program that is no longer there (Python uninstalled or moved). A bare name is looked up on PATH.
    $p = $Path.Trim('"')
    return [bool]($p -match '^[A-Za-z]:\\' -and -not (Test-Path -LiteralPath $p))
}

# ---- the list of what is working
function New-Check([string]$Id, [string]$Label, [string]$Status, [string]$Note, [string]$Fix = '', [bool]$Blocking = $false) {
    return [pscustomobject]@{ Id = $Id; Label = $Label; Status = $Status; Note = $Note; Fix = $Fix; Blocking = $Blocking }
}

function Get-RelayChecks($State, [bool]$ServerExpected = $true, [bool]$ToolsChecked = $true, [bool]$Activated = $false, $Py = $null, [bool]$PluginsChecked = $true) {
    # Returns the checks, in the order they are shown.
    $list = @()
    $checkMenu = 'open "Check Relay" in the Start menu'
    # Python
    if (-not $Py) {
        $pw = Join-Path $Target 'pythonw.path'
        if (Test-Path -LiteralPath $pw) {
            try {
                $guess = (Get-Content -LiteralPath $pw -TotalCount 1).Trim() -replace 'pythonw\.exe$', 'python.exe'
                if (Test-Path -LiteralPath $guess) { $Py = @{ Exe = $guess; Version = '' } }
            } catch { }
        }
        if (-not $Py) { $Py = Find-Python }
    }
    if ($Py) { $list += New-Check 'python' 'Python' 'OK' ('found' + $(if ($Py.Version) { ' (' + $Py.Version + ')' } else { '' })) }
    else { $list += New-Check 'python' 'Python' 'NOT YET' 'Python 3.11 or newer was not found.' 'Run: winget install -e --id Python.Python.3.12  then run the setup again.' $true }
    # Tools
    if (-not $MayInstall) { $list += New-Check 'tools' 'Tools (Git, Node.js, Bun, uv, Claude Code, MarkItDown)' 'NOT TESTED' 'not checked in a test run.' }
    elseif (-not $ToolsChecked) { $list += New-Check 'tools' 'Tools (Git, Node.js, Bun, uv, Claude Code, MarkItDown)' 'NOT YET' 'not installed on request (-NoTools).' 'Run the setup again without -NoTools.' }
    else {
        Update-ToolPath
        $missing = @(Select-Wanted @($toolList | Where-Object { -not (Test-ToolReady $_) }) (Test-MemoryWanted $State @(Get-PluginIds)) | ForEach-Object { $_.Cmd })
        if (-not (Find-Tool 'markitdown')) { $missing += 'markitdown' }
        if ($missing.Count) { $list += New-Check 'tools' 'Tools (Git, Node.js, Bun, uv, Claude Code, MarkItDown)' 'NOT YET' ('missing: ' + ($missing -join ', ')) 'Run the setup again and answer Y at the question about extra tools.' }
        else { $list += New-Check 'tools' 'Tools (Git, Node.js, Bun, uv, Claude Code, MarkItDown)' 'OK' 'all there' }
    }
    # Files
    $missingFiles = @('server.py', 'config.json') | Where-Object { -not (Test-Path -LiteralPath (Join-Path $Target $_)) }
    if ($missingFiles) { $list += New-Check 'files' 'Relay''s files' 'NOT YET' ('missing in ' + $Target + ': ' + ($missingFiles -join ', ')) 'Run the setup again; it copies them.' $true }
    else { $list += New-Check 'files' 'Relay''s files' 'OK' ('in ' + $Target) }
    # How Relay picks: the person's own Claude plan. Never blocking: Relay's built-in rules pick until it works.
    $byKey = Test-KeyChosen $Py
    $st = $(if ($byKey) { 'key' } else { Get-PlanState $Py })
    if ($st -eq 'ok' -and $script:PlanTest -eq 'failed') { $st = 'no_answer' }
    $on = Test-PlanOn $Py
    $meanwhile = ' Until then Relay chooses by itself, in a simpler way, and nothing is charged.'
    if ($byKey) { $list += New-Check 'plan' $PlanLabel 'OK' ('Relay uses your API key. To use your Claude plan instead, ' + $checkMenu + ' and say Y.') }
    elseif ($st -eq 'ok' -and $on) { $list += New-Check 'plan' $PlanLabel 'OK' 'Relay uses your own Claude plan.' }
    elseif ($st -eq 'untested') { $list += New-Check 'plan' $PlanLabel 'NOT TESTED' 'could not check Claude Code.' ('To check it: ' + $checkMenu + '.') }
    else {
        $note = $(if ($st -eq 'ok') { 'Relay is not switched to your plan yet.' } else { $PlanWords[$st] })
        $fix = $(if ($st -eq 'not_plan') { $PlanFix } else { 'To fix it: ' + $checkMenu + '.' })
        $list += New-Check 'plan' $PlanLabel 'NOT YET' ($note + $meanwhile) $fix
    }
    # Free models (the offload): information only, never a failure
    if ((Get-FreeModelsOn) -and (Get-FreeKeyCount) -gt 0) { $fmKeys = Get-FreeKeyCount; $list += New-Check 'freemodels' 'Free models' 'OK' ('on, ' + $fmKeys + $(if ($fmKeys -eq 1) { ' key' } else { ' keys' })) }
    elseif (-not (Get-SavedVar 'GROQ_API_KEY') -and ((Get-SavedVar 'GEMINI_API_KEY') -or (Get-SavedVar 'OPENROUTER_API_KEY'))) {
        # linked before 28 Dec 2026 with another provider: said, never a silent stop. That key stays saved.
        $list += New-Check 'freemodels' 'Free models' 'OK' 'off: free models now need a Groq key (Relay window, Set it up)'
    } else { $list += New-Check 'freemodels' 'Free models' 'OK' 'off (optional)' }
    # Activation
    $act = 'unknown'
    if (Test-PublicEdition $Target) { $act = 'public' }
    elseif ($Activated) { $act = 'ok' }
    elseif ($Py -and (Test-Path -LiteralPath (Join-Path $Target 'activation.py'))) {
        try {
            $o = & $Py.Exe -I -c "import sys; sys.path.insert(0, sys.argv[1]); import activation; print(activation.status(sys.argv[1], sys.argv[2]))" $Target (Join-Path $Target 'data') 2>$null
            if ($LASTEXITCODE -eq 0 -and $o) { $act = ([string]@($o)[-1]).Trim() }
        } catch { }
    }
    switch ($act) {
        'public' { $list += New-Check 'activation' 'Activation of this PC' 'OK' 'Public edition: no activation needed.' }
        { $_ -in 'ok', 'off' } { $list += New-Check 'activation' 'Activation of this PC' 'OK' 'activated.' }
        'cancelled' { $list += New-Check 'activation' 'Activation of this PC' 'NOT YET' 'your access was switched off.' 'Ask the person who invited you for a new PIN, then open Check Relay and type it.' $true }
        'lapsed'    { $list += New-Check 'activation' 'Activation of this PC' 'NOT YET' 'Relay could not confirm your access for 3 days.' 'Connect to the internet; Relay checks again by itself. Then open Check Relay.' $true }
        'not_activated' { $list += New-Check 'activation' 'Activation of this PC' 'NOT YET' 'not activated.' ('Open Check Relay and type your PIN, or double-click Activate-Relay.cmd in ' + $Target + '.') $true }
        default     { $list += New-Check 'activation' 'Activation of this PC' 'NOT TESTED' 'could not check it.' 'Open Check Relay once Python works.' }
    }
    # Server
    $port = Get-ServerPort
    if (-not $ServerExpected) { $list += New-Check 'server' 'Relay server' 'NOT YET' 'not started in this run (-NoStart). It starts when you sign in to Windows.' }
    elseif (Test-ServerUp $port 0) { $list += New-Check 'server' 'Relay server' 'OK' ('answers on port ' + $port + '.') }
    elseif ($script:PortNote) { $list += New-Check 'server' 'Relay server' 'NOT YET' $script:PortNote '' $true }
    else { $list += New-Check 'server' 'Relay server' 'NOT YET' ('does not answer on port ' + $port + '.') ('Open Check Relay and say Y to start it, or sign out of Windows and in again.') $true }
    # Sign-in tasks (never blocking: the Startup shortcuts start Relay too, only later)
    foreach ($spec in @(Get-RelayTaskSpecs)) {
        $ts = Get-RelayTaskState $spec.Name $spec.Role
        $fixTask = 'Open "Check Relay" in the Start menu and say Y to add it, or run the setup again. Until then the Startup folder starts it, a minute or two after you sign in.'
        switch ($ts) {
            'ok'          { $list += New-Check $spec.Id $spec.Label 'OK' ('the task "' + $spec.Name + '" starts it when you sign in.') }
            'missing'     { $list += New-Check $spec.Id $spec.Label 'NOT YET' ('the task "' + $spec.Name + '" is not there.') $fixTask }
            'gone'        { $list += New-Check $spec.Id $spec.Label 'NOT YET' 'Python, which Relay runs on, was removed or moved.' 'Open the setup file again to repair Relay.' }
            'off'         { $list += New-Check $spec.Id $spec.Label 'NOT YET' ('the task "' + $spec.Name + '" is switched off.') $fixTask }
            'old'         { $list += New-Check $spec.Id $spec.Label 'NOT YET' ('the task "' + $spec.Name + '" still starts it through a .vbs file, which this Windows may not be able to run.') $fixTask }
            'other'       { $list += New-Check $spec.Id $spec.Label 'NOT YET' ('a task named "' + $spec.Name + '" exists but starts something else.') 'Run the setup again; it replaces that task. Until then the Startup folder starts it.' }
            default       { $list += New-Check $spec.Id $spec.Label 'NOT TESTED' 'this Windows has no Task Scheduler commands. The Startup folder starts it.' }
        }
    }
    # Hooks, the terminal line and the Claude Code version: only while the Claude Code part is chosen
    $withCode = Test-RelayPart 'code'
    $hooksOk = $false
    $hookPython = ''
    try {
        $text = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $ClaudeDir 'settings.json')   # a path with non-English letters
        $hooksOk = $text -match 'route_hook\.py'
        if ($text -match '"command"\s*:\s*"\\"((?:[^"\\]|\\\\)+)\\"[^\r\n]*route_hook\.py') { $hookPython = $Matches[1] -replace '\\\\', '\' }
    } catch { }
    if (-not $withCode) { }
    elseif ($hooksOk -and (Test-ProgramGone $hookPython)) { $list += New-Check 'hooks' 'Relay inside Claude Code' 'NOT YET' 'Python, which Relay runs on, was removed or moved.' 'Open the setup file again to repair Relay.' $true }
    elseif ($hooksOk) { $list += New-Check 'hooks' 'Relay inside Claude Code' 'OK' 'Relay is in your Claude Code settings.' }
    else { $list += New-Check 'hooks' 'Relay inside Claude Code' 'NOT YET' 'Relay is not in your Claude Code settings.' 'Run the setup again; read what it says in step "Adding Relay to your Claude Code settings".' $true }
    # Terminal status line (4 Dec 2026): information only, never blocking. Yours is never replaced.
    $sl = ''
    if ($withCode -and $Py -and $hooksOk) { try { $sl = ((& $Py.Exe -I (Join-Path $Here 'relay_setup.py') statusline-check --settings (Join-Path $ClaudeDir 'settings.json') --relay $Target) -join '') -replace '^STATUSLINE: ', '' } catch { } }
    switch ($sl) {
        'relay'         { $list += New-Check 'terminal' 'Relay in the terminal' 'OK' 'the status line shows Relay''s pick.' }
        'relay-wrapped' { $list += New-Check 'terminal' 'Relay in the terminal' 'OK' 'your status line first, Relay''s pick under it.' }
        'other'         { $list += New-Check 'terminal' 'Relay in the terminal' 'OK' 'your own status line is kept; each message still shows Relay''s line.' }
        'none'          { $list += New-Check 'terminal' 'Relay in the terminal' 'OK' 'status line off; each message still shows Relay''s line.' }
        default         { }
    }
    # Claude Code version (autoCompactWindow needs 2.1.288 or later). Not run in test runs: it would call the real claude.
    if ($withCode -and $MayInstall -and -not $FakeBin) {
        $ccFile = Join-Path $Target 'claude_code_update.py'
        $cc = $null
        if ($Py -and (Test-Path -LiteralPath $ccFile)) { try { $cc = ((& $Py.Exe -I $ccFile --check) -join "`n") | ConvertFrom-Json } catch { } }
        if ($cc) {
            if (-not $cc.found) { $list += New-Check 'claudecode' 'Claude Code version' 'NOT YET' 'the "claude" command was not found.' 'Run the setup again and answer Y at the question about extra tools.' }
            elseif ($cc.ok) { $list += New-Check 'claudecode' 'Claude Code version' 'OK' ('' + $cc.version + ' (Relay needs ' + $cc.minimum + ' or later).') }
            else { $list += New-Check 'claudecode' 'Claude Code version' 'NOT YET' ('' + $(if ($cc.version) { $cc.version } else { 'unknown' }) + ' is older than ' + $cc.minimum + ', which the autoCompactWindow setting needs.') 'Press Update in the Relay window: Relay updates Claude Code then (Windows may ask you to click Yes).' }
        }
    }
    # Plugins
    if (-not $MayInstall) { $list += New-Check 'plugins' 'Plugins (claude-mem, superpowers, karpathy)' 'NOT TESTED' 'not checked in a test run.' }
    elseif (-not $PluginsChecked) { $list += New-Check 'plugins' 'Plugins (claude-mem, superpowers, karpathy)' 'NOT YET' 'not installed on request (-NoPlugins).' 'Run the setup again without -NoPlugins.' }
    elseif (-not (Find-Tool 'claude')) { $list += New-Check 'plugins' 'Plugins (claude-mem, superpowers, karpathy)' 'NOT YET' 'the "claude" command is missing, so they cannot be installed.' 'Run the setup again and answer Y at the question about extra tools.' }
    else {
        $have = @(Get-PluginIds)
        $memHere = $have -contains $MemPlugin
        $memory = Test-MemoryWanted $State $have
        $mem = $(if ($memHere) { '; claude-mem: ' + (Get-ClaudeMemTier) } elseif (-not $memory) { '; claude-mem: left out (optional)' })
        $lack = @(Select-Wanted $plugins $memory | Where-Object { $have -notcontains $_.Install } | ForEach-Object { ($_.Install -split '@')[0] })
        if ($lack.Count) { $list += New-Check 'plugins' 'Plugins (claude-mem, superpowers, karpathy)' 'NOT YET' ('missing: ' + ($lack -join ', ') + $mem) 'Run the setup again and answer Y at the question about extra tools.' }
        else { $list += New-Check 'plugins' 'Plugins (claude-mem, superpowers, karpathy)' 'OK' ('all installed' + $mem + '.') }
    }
    # By hand: the extension only for the browser chip; the Profile text for either chip
    $withBrowser = Test-RelayPart 'browser'
    $ext = [string]$State.extension
    if (-not $ext -and (Test-ExtensionSeen 0)) { $ext = 'seen' }
    $extFix = 'Open "Check Relay" in the Start menu and say Y to the browser extension steps. The folder to load is ' + (Join-Path $Target 'ext') + '.'
    if (-not $withBrowser) { }
    elseif ($ext -eq 'seen' -and (Test-ExtensionSeen ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - 7 * 86400))) { $list += New-Check 'extension' 'Browser extension (by hand)' 'OK' 'Relay saw it working.' }
    elseif ($ext -eq 'seen') { $list += New-Check 'extension' 'Browser extension (by hand)' 'OK' 'not heard from your browser for a week. Look for the card "Relay model picker" on the Extensions page.' }
    elseif ($ext -eq 'done') { $list += New-Check 'extension' 'Browser extension (by hand)' 'OK' 'you said it is done. Relay could not see it yet.' }
    else { $list += New-Check 'extension' 'Browser extension (by hand)' 'NOT YET' 'not loaded in the browser yet.' $extFix }
    # one line per Chromium browser found (13 Dec 2026): which of its profiles Relay saw. Optional, so never NOT YET.
    if ($withBrowser) {
        foreach ($b in @(Get-BrowserRows)) {
            $seenIn = @(@($b.profiles) | Where-Object { $_.state -eq 'seen' } | ForEach-Object { [string]$_.name })
            $lacking = @(@($b.profiles) | Where-Object { $_.state -ne 'seen' } | ForEach-Object { [string]$_.name })
            if ($seenIn.Count) {
                $note = 'Relay saw it in: ' + ($seenIn -join ', ') + '.'
                if ($lacking.Count) { $note += ' Not added (optional): ' + ($lacking -join ', ') + '.' }
                $list += New-Check ('extension-' + $b.id) ('Browser: ' + $b.name) 'OK' $note
            } else {
                $list += New-Check ('extension-' + $b.id) ('Browser: ' + $b.name) 'OK' 'not added here (optional). Press Add next to a profile in the Relay window (Browsers), or say Y to the browser steps.'
            }
        }
    }
    $prof = [string]$State.profile
    $profSeen = Test-ProfileSeen
    $profFix = 'Open "Check Relay" in the Start menu and say Y to the Profile text step. The text is in ' + (Join-Path $Target 'Chat-Tab-Instructions.txt') + '.'
    if (-not ($withBrowser -or (Test-RelayPart 'desk'))) { }
    elseif ($profSeen -eq 'match') { $list += New-Check 'profile' 'Profile text in Claude (by hand)' 'OK' 'Relay saw it in your Claude profile.' }
    elseif ($profSeen -eq 'old') { $list += New-Check 'profile' 'Profile text in Claude (by hand)' 'NOT YET' 'your Claude profile has an older Relay text.' $profFix }
    elseif ($prof -in 'done', 'seen') { $list += New-Check 'profile' 'Profile text in Claude (by hand)' 'OK' 'you said it is saved. Relay has not seen it yet (it looks when claude.ai is open with the extension).' }
    else { $list += New-Check 'profile' 'Profile text in Claude (by hand)' 'NOT YET' 'not pasted yet.' $profFix }
    return $list
}

function Show-RelayChecks($List) {
    Write-Host ''
    Write-Host 'Result' -ForegroundColor Cyan
    foreach ($c in $List) {
        $color = $(if ($c.Status -eq 'OK') { 'Green' } elseif ($c.Status -eq 'NOT TESTED') { 'Yellow' } else { 'Red' })
        Write-Host ('  {0,-10}  ' -f $c.Status) -NoNewline -ForegroundColor $color
        Write-Host ($c.Label + ': ' + $c.Note)
        if ($c.Status -ne 'OK' -and $c.Fix) { Write-Host ('              To fix: ' + $c.Fix) }
    }
}

function Test-CheckBlocks($C) {
    # True when this row is a failure that makes the run exit 1. The by-hand rows (extension, extension-<browser>, profile)
    # never do, whatever they were made with.
    if ([string]$C.Id -in 'extension', 'profile' -or [string]$C.Id -like 'extension-*') { return $false }
    return [bool]($C.Status -eq 'NOT YET' -and $C.Blocking)
}

function Get-Verdict($List, [bool]$Stopped = $false) {
    # @{ Line; Code }. The one line the window ends on.
    # The by-hand rows (the browser extension and the Profile text) are only ever information: a person does them later, so
    # NOT YET there never makes the exit code non-zero, whatever a row says (13 Dec 2026).
    $blocking = @($List | Where-Object { Test-CheckBlocks $_ } | ForEach-Object { $_.Label.ToLower() })
    $left = @($List | Where-Object { $_.Status -ne 'OK' -and -not (Test-CheckBlocks $_) } | ForEach-Object { $_.Label.ToLower() })
    if ($blocking.Count) {
        $what = (@($List | Where-Object { Test-CheckBlocks $_ } | ForEach-Object { $_.Label }) -join ', ')
        return @{ Line = ('Relay is NOT fully installed: ' + $what + '. Fix the lines marked NOT YET above (the "To fix" line says how), then run the setup again; what is done is kept.'); Code = 1 }
    }
    if ($left.Count) {
        $what = (@($List | Where-Object { $_.Status -ne 'OK' } | ForEach-Object { $_.Label }) -join ', ')
        return @{ Line = ('Relay is installed. Still to do or not tested: ' + $what + '. Open "Check Relay" in the Start menu to finish them. You can close this window.'); Code = 0 }
    }
    return @{ Line = 'Relay is installed. You can close this window.'; Code = 0 }
}
