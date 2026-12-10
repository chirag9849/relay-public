# Shared by Install-Relay.ps1 and Check-Relay.ps1 (dot-sourced, never run on its own).
# The caller sets these before it uses anything here:
#   $Target $ProfileDir $ClaudeDir $FakeBin $IsThrowaway $MayInstall $PythonExe $Here
# $FakeBin and the RELAY_TEST_* variables exist for tests only: while $FakeBin is set no real tool runs, no real
# program is opened and nothing is copied to the real clipboard.

function Say([string]$text)  { Write-Host ('  ' + $text) }
function Warn([string]$text) { Write-Host ('  NOTE: ' + $text) -ForegroundColor Yellow }

# ---- Public edition: a pack with Relay\edition.json saying public and no activation_policy.json needs no PIN activation
function Test-PublicEdition([string]$RelayDir) {
    try {
        $ed = Join-Path $RelayDir 'edition.json'
        if (-not (Test-Path -LiteralPath $ed)) { return $false }
        if (Test-Path -LiteralPath (Join-Path $RelayDir 'activation_policy.json')) { return $false }
        return ((Get-Content -Raw -LiteralPath $ed | ConvertFrom-Json).edition -eq 'public')
    } catch { return $false }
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
function Start-Hidden([string]$Vbs) {
    if ($FakeBin) { Write-Action ('START ' + $Vbs); return }
    Start-Process -FilePath (Join-Path $env:WINDIR 'System32\wscript.exe') -ArgumentList ('"' + $Vbs + '"') -WorkingDirectory (Split-Path $Vbs -Parent) -WindowStyle Hidden
}
function Test-ClaudeAppRunning {
    # The Claude desktop app has a window; Claude Code in a terminal does not count.
    if ($FakeBin) { return ($env:RELAY_TEST_CLAUDE_RUNNING -eq '1') }
    if ($IsThrowaway) { return $false }
    try { return [bool](@(Get-Process -Name 'Claude' -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 }).Count) }
    catch { return $false }
}

# ---- asking questions (never waits when nobody can answer)
function Test-CanAsk {
    $redirected = [Console]::IsInputRedirected -and -not ($FakeBin -and $env:RELAY_TEST_INTERACTIVE)
    return ((-not $redirected) -and [Environment]::UserInteractive)
}
function Read-Answer([string]$Prompt) {
    # The typed line, or $null when nobody can answer.
    if (-not (Test-CanAsk)) { return $null }
    # Written separately: Read-Host does not always print its own prompt.
    Write-Host $Prompt -NoNewline
    try {
        if ($FakeBin -and $env:RELAY_TEST_INTERACTIVE) { $t = [Console]::In.ReadLine(); Write-Host ''; return $t }
        return [string](Read-Host)
    } catch { Write-Host ''; return $null }
}
function Read-Secret([string]$Prompt) {
    # What was typed without showing it (trimmed), or $null when nobody can answer.
    if (-not (Test-CanAsk)) { return $null }
    try {
        if ($FakeBin -and $env:RELAY_TEST_INTERACTIVE) { Write-Host $Prompt -NoNewline; $t = [Console]::In.ReadLine(); Write-Host ''; if ($null -eq $t) { return $null }; return $t.Trim() }
        $secure = Read-Host -Prompt $Prompt -AsSecureString
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try { return ([Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)).Trim() } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    } catch { Write-Host ''; return $null }
}
function Wait-Enter([string]$Prompt) {
    # $false when nobody can answer.
    $a = Read-Answer $Prompt
    return ($null -ne $a)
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
    if ($FakeBin) { $more = [string]$env:RELAY_TEST_REGISTRY_PATH }
    else {
        $more = @([Environment]::GetEnvironmentVariable('Path', 'Machine'), [Environment]::GetEnvironmentVariable('Path', 'User'),
                  (Join-Path $env:USERPROFILE '.local\bin'), (Join-Path $env:USERPROFILE '.bun\bin')) -join ';'
    }
    foreach ($d in $more.Split(';')) {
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
        $lines = @(& $Exe @Arguments 2>&1 | ForEach-Object { [string]$_ })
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
$plugins = @(
    @{ Label = 'claude-mem plugin (remembers what each session did and loads a summary at the next start)'
       Market = 'thedotmack/claude-mem'; Install = 'claude-mem@thedotmack' },
    @{ Label = 'superpowers plugin (planning, debugging and testing skills)'
       Market = 'anthropics/claude-plugins-official'; Install = 'superpowers@claude-plugins-official' },
    @{ Label = 'karpathy skills plugin (keeps code changes small and checked)'
       Market = 'multica-ai/andrej-karpathy-skills'; Install = 'andrej-karpathy-skills@karpathy-skills' }
)

function Test-ToolReady($Tool) {
    $path = Find-Tool $Tool.Cmd
    if (-not $path) { return $false }
    if ($Tool.Cmd -ne 'node') { return $true }
    try { return ([version](([string](& $path --version)).Trim().TrimStart('v') -replace '-.*$', '')) -ge [version]'20.12' }
    catch { return $false }
}

function Get-ClaudeList([string[]]$Arguments) {
    # The items of a "claude ... --json" list, or nothing when claude is missing or cannot say.
    $claude = Find-Tool 'claude'
    if (-not $claude) { return }
    try {
        $out = & $claude @Arguments
        if ($LASTEXITCODE -ne 0) { return }
        $parsed = ($out -join "`n") | ConvertFrom-Json
        $parsed | ForEach-Object { $_ }
    } catch { }
}
function Get-PluginIds { Get-ClaudeList @('plugin', 'list', '--json') | ForEach-Object { $_.id } }

# ---- the API key
# Relay uses only the key it is given, kept as RELAY_ANTHROPIC_API_KEY. This code never reads, copies, creates,
# changes or removes ANTHROPIC_API_KEY (Claude Code reads it and can bill that key), and relay.get_key never uses it.
function Get-SavedVar([string]$Name) {
    # A test run (fake tools, or a throwaway profile) never reads or writes the real user variables.
    $v = $null
    if (-not ($FakeBin -or $IsThrowaway)) { $v = [Environment]::GetEnvironmentVariable($Name, 'User') }
    if (-not $v) { $v = [Environment]::GetEnvironmentVariable($Name, 'Process') }
    return $v
}
function Set-UserVar([string]$Name, $Value) { Write-Action ('SETVAR ' + $Name); [Environment]::SetEnvironmentVariable($Name, $Value, $(if ($FakeBin -or $IsThrowaway) { 'Process' } else { 'User' })) }

function Show-KeyLine {
    Say 'Relay uses this key to pick models and to check replies to your Code tab, terminal and claude.ai messages, billed by Anthropic to you. Checks of replies run for two weeks only: at most Rs 400 in the first week and Rs 250 in the second, then none. Picking models costs up to Rs 300 a month. Chat text stays on this PC apart from what goes to Anthropic with this key, unless the person who gave you Relay switches on message sharing (Relay then shows you a notice first, and you can stop it at any time); otherwise only anonymous counts and daily saving totals (numbers, no words) are shared.'
}

function Show-KeyGuide {
    Say 'Relay needs your own Anthropic key. It is required: Relay does not work without it.'
    Say 'How to get one (about 3 minutes):'
    Say '  1. Open https://console.anthropic.com/settings/keys and sign in (make an account if you have none).'
    Say '  2. Click "Create Key", give it any name, and copy the key (it starts with sk-ant).'
    Say '  3. The account needs credit: open https://console.anthropic.com/settings/billing and add a few dollars.'
    Say '     Without credit Anthropic refuses every call and I will say so.'
    Say 'Relay uses only a key you give it here. It does not use other keys on this PC.'
    Show-KeyLine
}

function Save-Key([string]$Value) {
    Set-UserVar 'RELAY_ANTHROPIC_API_KEY' $Value
    $env:RELAY_ANTHROPIC_API_KEY = $Value
}

function Test-AnthropicKey([string]$Value) {
    # One tiny call to the cheapest model (1 token out). Returns @{ Kind; Code }:
    #   ok | refused (wrong key) | nocredit | busy (429 or 5xx) | offline | unknown
    $base = 'https://api.anthropic.com'
    if ($FakeBin -and $env:RELAY_TEST_API_URL) { $base = $env:RELAY_TEST_API_URL }
    $body = [Text.Encoding]::UTF8.GetBytes('{"model":"claude-haiku-5-5","max_tokens":1,"messages":[{"role":"user","content":"hi"}]}')
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $r = Invoke-WebRequest -UseBasicParsing -Method Post -Uri ($base.TrimEnd('/') + '/v1/messages') -Body $body `
            -ContentType 'application/json' -Headers @{ 'x-api-key' = $Value; 'anthropic-version' = '2026-10-21' } `
            -UserAgent 'Relay-Setup/1' -TimeoutSec 20
        return @{ Kind = 'ok'; Code = [int]$r.StatusCode }
    } catch {
        $code = 0; $text = ''
        try { if ($_.ErrorDetails -and $_.ErrorDetails.Message) { $text = [string]$_.ErrorDetails.Message } } catch { }
        try {
            $resp = $_.Exception.Response
            if ($resp) {
                $code = [int]$resp.StatusCode
                if (-not $text) { $reader = New-Object IO.StreamReader($resp.GetResponseStream()); $text = [string]$reader.ReadToEnd() }
            }
        } catch { }
        if ($code -eq 401 -or $code -eq 403) { return @{ Kind = 'refused'; Code = $code } }
        if (($code -eq 400 -or $code -eq 402) -and $text -match '(?i)credit|billing') { return @{ Kind = 'nocredit'; Code = $code } }
        if ($code -eq 429 -or $code -ge 500) { return @{ Kind = 'busy'; Code = $code } }
        if ($code -eq 0) { return @{ Kind = 'offline'; Code = 0 } }
        return @{ Kind = 'unknown'; Code = $code }
    }
}

function Invoke-KeyEntry([string]$Seed = '') {
    # Asks for the key until it works or the person stops. Returns 'ok', 'untested' (saved, could not be tested) or 'stop'.
    $entered = $Seed
    $soft = 0
    $pause = $(if ($FakeBin) { 0 } else { 4 })
    while ($true) {
        if (-not $entered) {
            $entered = Read-Secret '  Paste your Anthropic key here (nothing shows while you paste), then press Enter: '
            if ($null -eq $entered) { Warn 'This window cannot ask questions, so it cannot get the key.'; return 'stop' }
            if (-not $entered) {
                Say 'Nothing was typed. The key is required.'
                $a = Read-Answer '  Press Enter to try again, or type Q to stop the setup: '
                if ($null -eq $a -or $a -match '^\s*q') { return 'stop' }
                continue
            }
            $soft = 0
        }
        Say 'Testing the key with one tiny call to Anthropic (it costs a fraction of a paisa)...'
        $r = Test-AnthropicKey $entered
        if ($r.Kind -eq 'ok') {
            Save-Key $entered
            $entered = $null
            Say 'The key works. Saved for Relay as the user environment variable RELAY_ANTHROPIC_API_KEY (not written to any file).'
            return 'ok'
        }
        if ($r.Kind -eq 'refused') {
            Warn 'Anthropic does not accept this key: it is wrong, cut short, or was deleted.'
            Say 'Copy the whole key again (it starts with sk-ant) or create a new one at https://console.anthropic.com/settings/keys.'
            $a = Read-Answer '  Press Enter to paste the key again, or type Q to stop the setup: '
            if ($null -eq $a -or $a -match '^\s*q') { return 'stop' }
            $entered = ''
            continue
        }
        if ($r.Kind -eq 'nocredit') {
            Warn 'The key is real, but the Anthropic account has no credit, so Anthropic refuses every call.'
            Say 'Add credit at https://console.anthropic.com/settings/billing (a few dollars is plenty), then test again.'
            $a = Read-Answer '  Press Enter to test this key again, type N to paste a different key, or Q to stop the setup: '
            if ($null -eq $a -or $a -match '^\s*q') { return 'stop' }
            if ($a -match '^\s*n') { $entered = '' }
            continue
        }
        # busy, offline or unknown: the key itself was not judged
        $soft++
        if ($r.Kind -eq 'busy') { Warn ('Anthropic is busy right now (it answered with code ' + $r.Code + '). This is not a problem with your key.') }
        elseif ($r.Kind -eq 'offline') { Warn 'Could not reach Anthropic. Check this PC''s internet connection.' }
        else { Warn ('Anthropic gave an answer I do not understand (code ' + $r.Code + ').') }
        if ($soft -lt 2) {
            Say 'Trying once more in a few seconds...'
            Start-Sleep -Seconds $pause
            continue
        }
        $a = Read-Answer '  Press Enter to test again, type S to save the key without testing it (the list at the end will say NOT TESTED), or Q to stop the setup: '
        if ($null -eq $a -or $a -match '^\s*q') { return 'stop' }
        if ($a -match '^\s*s') {
            Save-Key $entered
            $entered = $null
            Warn 'Saved the key WITHOUT testing it. Open Check Relay later, when you are online, to test it.'
            return 'untested'
        }
        $soft = 1
    }
}

function Invoke-KeyStep([bool]$Skip) {
    # Returns 'ok', 'untested', 'saved' (an update: kept, not tested), 'missing' or 'stop'.
    $own = Get-SavedVar 'RELAY_ANTHROPIC_API_KEY'
    if ($Skip) {
        if ($own) { Say 'A key is already saved for Relay. Not tested during an update.'; return 'saved' }
        Warn 'Relay needs your own Anthropic key and none is saved. To add it: open "Check Relay" in the Start menu, or double-click Check-Relay.cmd in the Relay folder.'
        return 'missing'
    }
    if ($own) {
        Say 'A key is already saved for Relay. Testing it with one tiny call...'
        $r = Test-AnthropicKey $own
        if ($r.Kind -eq 'ok') { Say 'The saved key works. Kept.'; return 'ok' }
        if ($r.Kind -in 'busy', 'offline', 'unknown') {
            Warn 'Could not test the saved key right now. It is kept; the list at the end says NOT TESTED. Open Check Relay later to test it.'
            return 'untested'
        }
        if ($r.Kind -eq 'refused') { Warn 'Anthropic no longer accepts the key saved for Relay. It needs a new one.'; return (Invoke-KeyEntry) }
        Warn 'The saved key has no credit left at Anthropic.'
        Say 'Add credit at https://console.anthropic.com/settings/billing.'
        $a = Read-Answer '  Press Enter to test it again, or type N to paste a different key, or Q to stop: '
        if ($null -eq $a -or $a -match '^\s*q') { return 'stop' }
        if ($a -match '^\s*n') { return (Invoke-KeyEntry) }
        return (Invoke-KeyEntry $own)
    }
    return (Invoke-KeyEntry)
}

# ---- free AI models for side work (the offload): a choice at install time, for everyone (4 Dec 2026)
# A provider key goes only into the user environment variable its provider reads, through the one function Set-UserVar:
# never a file, never a log, never shown. Relay itself never calls a paid model. An update never asks and never changes the choice.
$FreeTitle = 'Use free AI models for side work (optional)'
$FreeWords = @(
    'What it does: Claude hands small side tasks, such as summaries, rewording and boilerplate, to free AI models and checks the result. This saves your Claude usage.',
    'What is sent: the side task, and text files from this PC that Claude passes along for it (inside your working folder only). Passwords, keys, codes, card, bank and ID numbers and health details are never sent, in a file or anywhere else.',
    'What you need: one free key. Get it at console.groq.com (Groq: free, no card). A Gemini key and an OpenRouter key can be added too, and each can be skipped.',
    'You can switch it off any time in the Relay window.'
)
$FreeProviders = @(
    @{ Id = 'groq';       Var = 'GROQ_API_KEY';       Label = 'Groq';          Base = 'https://api.groq.com/openai/v1';                        Path = '/models';   Where = 'console.groq.com, free, no card' },
    @{ Id = 'gemini';     Var = 'GEMINI_API_KEY';     Label = 'Google Gemini'; Base = 'https://generativelanguage.googleapis.com/v1beta/openai'; Path = '/models';   Where = 'aistudio.google.com/apikey, free' },
    @{ Id = 'openrouter'; Var = 'OPENROUTER_API_KEY'; Label = 'OpenRouter';    Base = 'https://openrouter.ai/api/v1';                           Path = '/auth/key'; Where = 'openrouter.ai/keys, free models only' }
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
    # Only the variables the three providers read; any other name is refused here.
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
    # data\offload.json is what "relay offload on" and "relay offload off" write; without it config.json decides.
    try {
        $j = Get-Content -Raw -LiteralPath (Join-Path (Join-Path $Target 'data') 'offload.json') | ConvertFrom-Json
        if ($j.enabled -is [bool]) { return [bool]$j.enabled }
    } catch { }
    try { return ((Get-Content -Raw -LiteralPath (Join-Path $Target 'config.json') | ConvertFrom-Json).offload.enabled -eq $true) } catch { return $false }
}

function Read-YesNo([string]$Prompt, [bool]$Default) {
    # $true or $false; $null when nobody can answer. Enter takes the default. Anything else is asked again, three times, then it is no.
    for ($i = 0; $i -lt 3; $i++) {
        $a = Read-Answer $Prompt
        if ($null -eq $a) { return $null }
        if ($a -match '^\s*$') { return $Default }
        if ($a -match '^\s*(y|yes)\s*$') { return $true }
        if ($a -match '^\s*(n|no)\s*$') { return $false }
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
            $Secret = Read-Secret $ask
            if (-not $Secret) { return $(if ($saved) { 'kept' } else { 'skipped' }) }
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
            $a = Read-Answer '  Press Enter to paste it again, or type S to skip: '
            if ($null -eq $a -or $a -match '^\s*s') { return 'bad' }
            $Secret = ''
            continue
        }
        if ($r.Kind -eq 'busy') { Warn ($Prov.Label + ' is busy right now (code ' + $r.Code + ').') }
        elseif ($r.Kind -eq 'offline') { Warn ('Could not reach ' + $Prov.Label + '. Check this PC''s internet connection.') }
        else { Warn ($Prov.Label + ' gave an answer I do not understand (code ' + $r.Code + ').') }
        Warn 'The key was NOT saved, because it could not be tested. You can add it later in the Relay window ("Add or change a key").'
        return 'bad'
    }
}

function Invoke-FreeModelsKeys {
    # Asks for the three keys (an unattended run takes them from the environment only). Returns how many are good (new or kept).
    $good = 0
    foreach ($p in $FreeProviders) {
        $seed = ''
        if (-not (Test-CanAsk)) { $seed = [string](Get-SavedVar $p.Var) }
        elseif ($p.Id -eq 'gemini') { Say 'Google may use text sent through its free tier to improve its products.' }
        $res = Invoke-FreeKeyEntry $p $seed
        if ($res -in 'ok', 'kept') { $good++ }
    }
    return $good
}

function Invoke-FreeModelsChoice([string]$Switch, [bool]$IsOwner) {
    # The question and the keys. $Switch is '', 'yes' or 'no' (-FreeModels). Returns @{ Choice = 'yes' | 'no'; Keys = n }.
    # Nothing is written and nothing is asked for no.
    if ($Switch -ne 'no') {
        foreach ($l in $FreeWords) { Say $l }
        if ($IsOwner) { Say 'On your own copy, plain money amounts (a price, a total) may also be sent. Card, bank and account numbers never are.' }
    }
    $choice = 'no'
    if ($Switch -eq 'yes') { $choice = 'yes' }
    elseif ($Switch -ne 'no') {
        $prompt = $(if ($IsOwner) { '  Use free AI models for side work? (Y/n) ' } else { '  Use free AI models for side work? (y/N) ' })
        $a = Read-YesNo $prompt $IsOwner
        if ($null -eq $a) { Say 'This window cannot ask questions, so free models stay off. You can switch them on any time in the Relay window.' }
        elseif ($a) { $choice = 'yes' }
    }
    if ($choice -ne 'yes') { return @{ Choice = 'no'; Keys = 0 } }
    return @{ Choice = 'yes'; Keys = (Invoke-FreeModelsKeys) }
}

# ---- what is saved about this setup (no secrets): the by-hand steps and the key test
function Read-State {
    $s = @{ key = ''; extension = ''; profile = '' }
    try {
        $j = Get-Content -Raw -LiteralPath (Join-Path $Target 'setup-state.json') | ConvertFrom-Json
        foreach ($k in 'key', 'extension', 'profile') { if ($j.$k) { $s[$k] = [string]$j.$k } }
    } catch { }
    return $s
}
function Write-State($State) {
    if (-not (Test-Path -LiteralPath $Target)) { return }
    try {
        $o = [ordered]@{ key = [string]$State.key; extension = [string]$State.extension; profile = [string]$State.profile }
        [IO.File]::WriteAllText((Join-Path $Target 'setup-state.json'), ($o | ConvertTo-Json), (New-Object System.Text.UTF8Encoding($false)))
    } catch { }
}

function Get-ServerPort {
    $port = 8765
    try { $port = [int]((Get-Content -Raw -LiteralPath (Join-Path $Target 'config.json') | ConvertFrom-Json).server.port) } catch { }
    return $port
}
function Test-ServerUp([int]$Port, [int]$Seconds = 0) {
    $end = (Get-Date).AddSeconds($Seconds)
    do {
        try {
            $r = Invoke-WebRequest -UseBasicParsing -Uri ("http://127.0.0.1:$Port/api/pause") -TimeoutSec 2
            if ($r.StatusCode -eq 200) { return $true }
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
    return $false
}

# ---- the two steps only you can do
function Invoke-ExtensionStep([bool]$ServerUp, [double]$Since, $State) {
    $extDir = Join-Path $Target 'ext'
    if ($State.extension -in 'seen', 'done') { Say 'Done earlier. Skipped.'; return }
    if (Test-ExtensionSeen 0) { $State.extension = 'seen'; Say 'Relay already saw the extension working. Skipped.'; return }
    if (-not (Test-CanAsk)) {
        Say ('This window cannot wait for you, so the extension is left for later. Folder to load: ' + $extDir)
        $State.extension = 'later'; return
    }
    Say 'This one is done by you, in your browser. About 2 minutes. I wait for you after each part.'
    Say 'First I will copy the extension folder''s path to the clipboard (this replaces whatever you copied before) and open the folder.'
    $null = Wait-Enter '  Press Enter to continue: '
    $copied = Copy-ToClipboard $extDir
    $null = Open-Thing 'explorer.exe' ('"' + $extDir + '"')
    if ($copied) { Say ('Copied to the clipboard: ' + $extDir) } else { Say ('The folder is: ' + $extDir) }
    Say 'Now, in Brave (Chrome works the same):'
    Say '  1. Click the address bar at the top, type  brave://extensions  and press Enter. (Chrome: chrome://extensions)'
    Say '  2. At the top right, switch "Developer mode" ON.'
    Say '  3. Click "Load unpacked" (top left).'
    Say '  4. In the window that opens, click the address bar at its top, press Ctrl+V to paste the path, press Enter,'
    Say '     then click "Select Folder".'
    Say '  5. A card called "Relay model picker" appears, switched on. If it shows an error, tell the person who invited you.'
    Say 'Do not delete that folder later: the browser reads the extension from it.'
    $null = Wait-Enter '  Press Enter when the card "Relay model picker" is there: '
    $wait = $(if ($FakeBin -and $env:RELAY_TEST_WAIT) { [int]$env:RELAY_TEST_WAIT } else { 45 })
    while ($true) {
        if ($ServerUp) {
            Say ('Now open https://claude.ai, start a new chat and type a few words (do not send them). I look for Relay''s chip for up to ' + $wait + ' seconds...')
            $end = (Get-Date).AddSeconds($wait)
            do {
                if (Test-ExtensionSeen $Since) { $State.extension = 'seen'; Say 'Relay saw the extension work.'; return }
                Start-Sleep -Seconds 1
            } while ((Get-Date) -lt $end)
            $a = Read-Answer '  I did not see it yet. Press Enter to look again, type D if the chip shows for you, or L to do it later: '
        } else {
            $a = Read-Answer '  Does a small Relay chip show next to the message box on claude.ai? Type D for done, or L for later: '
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
    $null = Wait-Enter '  Press Enter to continue: '
    $copied = Copy-ToClipboard (Get-Content -Raw -Encoding UTF8 -LiteralPath $chatText)
    $opened = Open-Thing 'https://claude.ai/settings/profile'
    if ($copied) { Say 'The Relay text is now in the clipboard.' }
    else {
        Warn ('Could not copy it. Select the text below with the mouse, copy it, or open this file: ' + $chatText)
        Write-Host ''
        Get-Content -LiteralPath $chatText | ForEach-Object { Write-Host ('    ' + $_) }
        Write-Host ''
    }
    if ($opened) { Say 'The page https://claude.ai/settings/profile opened in your browser.' }
    else { Say 'Open https://claude.ai/settings/profile in your browser (or open Claude, Settings, Profile).' }
    Say 'In that page:'
    Say '  1. Sign in if it asks.'
    Say '  2. Find the box "What personal preferences should Claude consider in responses?" and click inside it.'
    if ($seen -eq 'old') { Say '  3. Select the old Relay lines (they start with "Model advice (Relay):") and press Ctrl+V to paste over them.' }
    else { Say '  3. Press Ctrl+V to paste. If the box already has your own text, click at its end first so yours stays.' }
    Say '  4. Click "Save" under the box.'
    $a = Read-Answer '  Type D when you have saved it, or L to do it later: '
    if ($null -ne $a -and $a -match '^\s*d') {
        if (Wait-ProfileSeen $stepStart) { $State.profile = 'seen'; Say 'Relay saw the text in your Claude profile. Done.' }
        else { $State.profile = 'done'; Say 'Noted as done. Relay has not seen it yet; it looks whenever claude.ai is open with the Relay extension.' }
    }
    else { $State.profile = 'later'; Say ('Left for later. The text is saved in ' + $chatText) }
}

# ---- the sign-in tasks (Windows runs Startup shortcuts last, minutes after sign-in; a task starts at once)
# One code path makes every one of them: the server's, the desk helper's and the game watcher's. The Startup shortcuts stay
# as the fallback; a second copy never runs (the server's port, the desk helper's and the watcher's mutex).
function Register-RelayStartTask([string]$Name, [string]$Vbs, [string]$Description = 'Starts the Relay server (hidden) when you sign in to Windows.') {
    # A per-user task needs no administrator rights. -Force replaces the one an earlier install made.
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $a = New-ScheduledTaskAction -Execute (Join-Path $env:WINDIR 'System32\wscript.exe') -Argument ('"' + $Vbs + '"') -WorkingDirectory (Split-Path $Vbs -Parent)
    $t = New-ScheduledTaskTrigger -AtLogOn -User $me
    $s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
    $p = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $Name -Description $Description -Action $a -Trigger $t -Settings $s -Principal $p -Force | Out-Null
}

function Get-RelayTaskSpecs {
    # The sign-in tasks this run is about. A task whose name is empty (a throwaway run) is left out. The game watcher is
    # not in the pack: it has a task only where its Start-GameWatch.vbs is in the install folder.
    $specs = @()
    if ($TaskName) {
        $specs += [pscustomobject]@{ Id = 'task_server'; Name = $TaskName; Vbs = (Join-Path $Target 'Start-RelayServer.vbs')
            Label = 'Relay server starts at sign-in'; Description = 'Starts the Relay server (hidden) when you sign in to Windows.' }
    }
    if ($DeskTaskName) {
        $specs += [pscustomobject]@{ Id = 'task_desk'; Name = $DeskTaskName; Vbs = (Join-Path $Target 'Start-DeskHelper.vbs')
            Label = 'Desk helper starts at sign-in'; Description = 'Starts the Relay desk helper (hidden, click only) when you sign in to Windows.' }
    }
    if ($WatchTaskName -and (Test-Path -LiteralPath (Join-Path $Target 'Start-GameWatch.vbs'))) {
        $specs += [pscustomobject]@{ Id = 'task_watch'; Name = $WatchTaskName; Vbs = (Join-Path $Target 'Start-GameWatch.vbs')
            Label = 'Game watcher starts at sign-in'; Description = 'Starts the Relay game watcher (hidden) when you sign in to Windows.' }
    }
    return $specs     # callers wrap it in @()
}

function Get-RelayTaskState([string]$Name, [string]$Vbs) {
    # 'ok' (there, starts this Relay's file, not switched off), 'off' (there but disabled), 'other' (the name is used for
    # something else), 'missing', or 'unavailable' (this Windows has no Task Scheduler commands).
    if (-not (Get-Command Get-ScheduledTask -ErrorAction SilentlyContinue)) { return 'unavailable' }
    try { $t = Get-ScheduledTask -TaskName $Name -ErrorAction Stop } catch { return 'missing' }
    $ours = @($t.Actions | Where-Object { $_.Arguments -and $_.Arguments.IndexOf($Vbs, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
    if (-not $ours.Count) { return 'other' }
    if ([string]$t.State -eq 'Disabled') { return 'off' }
    return 'ok'
}

# ---- the list of what is working
function New-Check([string]$Id, [string]$Label, [string]$Status, [string]$Note, [string]$Fix = '', [bool]$Blocking = $false) {
    return [pscustomobject]@{ Id = $Id; Label = $Label; Status = $Status; Note = $Note; Fix = $Fix; Blocking = $Blocking }
}

function Get-RelayChecks($State, [string]$KeyResult = '', [bool]$KeyRequired = $true, [bool]$ServerExpected = $true, [bool]$ToolsChecked = $true, [bool]$Activated = $false, $Py = $null, [bool]$PluginsChecked = $true) {
    # $KeyResult: what the key step found ('' = test the saved key now). Returns the checks, in the order they are shown.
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
        $missing = @($toolList | Where-Object { -not (Test-ToolReady $_) } | ForEach-Object { $_.Cmd })
        if (-not (Find-Tool 'markitdown')) { $missing += 'markitdown' }
        if ($missing.Count) { $list += New-Check 'tools' 'Tools (Git, Node.js, Bun, uv, Claude Code, MarkItDown)' 'NOT YET' ('missing: ' + ($missing -join ', ')) 'Run the setup again and answer Y at the question about extra tools.' }
        else { $list += New-Check 'tools' 'Tools (Git, Node.js, Bun, uv, Claude Code, MarkItDown)' 'OK' 'all there' }
    }
    # Files
    $missingFiles = @('server.py', 'config.json') | Where-Object { -not (Test-Path -LiteralPath (Join-Path $Target $_)) }
    if ($missingFiles) { $list += New-Check 'files' 'Relay''s files' 'NOT YET' ('missing in ' + $Target + ': ' + ($missingFiles -join ', ')) 'Run the setup again; it copies them.' $true }
    else { $list += New-Check 'files' 'Relay''s files' 'OK' ('in ' + $Target) }
    # Key
    $own = Get-SavedVar 'RELAY_ANTHROPIC_API_KEY'
    $kr = $KeyResult
    if (-not $kr) {
        if (-not $own) { $kr = 'missing' }
        elseif (-not $MayInstall) { $kr = 'saved' }
        else {
            $t = Test-AnthropicKey $own
            $kr = switch ($t.Kind) { 'ok' { 'ok' } 'refused' { 'refused' } 'nocredit' { 'nocredit' } default { 'untested' } }
        }
    }
    $keyLabel = 'Your Anthropic key'
    switch ($kr) {
        'ok'       { $list += New-Check 'key' $keyLabel 'OK' 'saved and tested: Anthropic accepted it.' }
        'saved'    { $list += New-Check 'key' $keyLabel $(if ($State.key -eq 'ok') { 'OK' } else { 'NOT TESTED' }) 'saved (not tested during this run).' ('To test it: ' + $checkMenu + '.') }
        'untested' { $list += New-Check 'key' $keyLabel 'NOT TESTED' 'saved, but I could not test it (no internet, or Anthropic busy).' ('When you are online: ' + $checkMenu + '.') }
        'refused'  { $list += New-Check 'key' $keyLabel 'NOT YET' 'Anthropic does not accept the saved key.' ('Paste a new key: ' + $checkMenu + '.') $KeyRequired }
        'nocredit' { $list += New-Check 'key' $keyLabel 'NOT YET' 'the key is fine but the account has no credit.' 'Add credit at https://console.anthropic.com/settings/billing, then open Check Relay.' $KeyRequired }
        default    { $list += New-Check 'key' $keyLabel 'NOT YET' 'no key is saved. Relay needs one.' ('Create one at https://console.anthropic.com/settings/keys, then ' + $checkMenu + ' and paste it.') $KeyRequired }
    }
    # Free models (the offload): information only, never a failure
    if (Get-FreeModelsOn) { $fmKeys = Get-FreeKeyCount; $list += New-Check 'freemodels' 'Free models' 'OK' ('on, ' + $fmKeys + $(if ($fmKeys -eq 1) { ' key' } else { ' keys' })) }
    else { $list += New-Check 'freemodels' 'Free models' 'OK' 'off (optional)' }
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
    else { $list += New-Check 'server' 'Relay server' 'NOT YET' ('does not answer on port ' + $port + '.') ('Open Check Relay and say Y to start it, or sign out of Windows and in again, or double-click Start-RelayServer.vbs in ' + $Target + '.') $true }
    # Sign-in tasks (never blocking: the Startup shortcuts start Relay too, only later)
    foreach ($spec in @(Get-RelayTaskSpecs)) {
        $ts = Get-RelayTaskState $spec.Name $spec.Vbs
        $fixTask = 'Open "Check Relay" in the Start menu and say Y to add it, or run the setup again. Until then the Startup folder starts it, a minute or two after you sign in.'
        switch ($ts) {
            'ok'          { $list += New-Check $spec.Id $spec.Label 'OK' ('the task "' + $spec.Name + '" starts it when you sign in.') }
            'missing'     { $list += New-Check $spec.Id $spec.Label 'NOT YET' ('the task "' + $spec.Name + '" is not there.') $fixTask }
            'off'         { $list += New-Check $spec.Id $spec.Label 'NOT YET' ('the task "' + $spec.Name + '" is switched off.') $fixTask }
            'other'       { $list += New-Check $spec.Id $spec.Label 'NOT YET' ('a task named "' + $spec.Name + '" exists but starts something else.') 'Run the setup again; it replaces that task. Until then the Startup folder starts it.' }
            default       { $list += New-Check $spec.Id $spec.Label 'NOT TESTED' 'this Windows has no Task Scheduler commands. The Startup folder starts it.' }
        }
    }
    # Hooks
    $hooksOk = $false
    try { $hooksOk = ((Get-Content -Raw -LiteralPath (Join-Path $ClaudeDir 'settings.json')) -match 'route_hook\.py') } catch { }
    if ($hooksOk) { $list += New-Check 'hooks' 'Claude Code hooks' 'OK' 'Relay is in your Claude Code settings.' }
    else { $list += New-Check 'hooks' 'Claude Code hooks' 'NOT YET' 'Relay is not in your Claude Code settings.' 'Run the setup again; read what it says in step "Adding Relay to your Claude Code settings".' $true }
    # Terminal status line (4 Dec 2026): information only, never blocking. Yours is never replaced.
    $sl = ''
    if ($Py -and $hooksOk) { try { $sl = ((& $Py.Exe -I (Join-Path $Here 'relay_setup.py') statusline-check --settings (Join-Path $ClaudeDir 'settings.json') --relay $Target) -join '') -replace '^STATUSLINE: ', '' } catch { } }
    switch ($sl) {
        'relay'         { $list += New-Check 'terminal' 'Relay in the terminal' 'OK' 'the status line shows Relay''s pick.' }
        'relay-wrapped' { $list += New-Check 'terminal' 'Relay in the terminal' 'OK' 'your status line first, Relay''s pick under it.' }
        'other'         { $list += New-Check 'terminal' 'Relay in the terminal' 'OK' 'your own status line is kept; each message still shows Relay''s line.' }
        'none'          { $list += New-Check 'terminal' 'Relay in the terminal' 'OK' 'status line off; each message still shows Relay''s line.' }
        default         { }
    }
    # Claude Code version (autoCompactWindow needs 2.1.288 or later). Not run in test runs: it would call the real claude.
    if ($MayInstall -and -not $FakeBin) {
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
        $lack = @($plugins | Where-Object { $have -notcontains $_.Install } | ForEach-Object { ($_.Install -split '@')[0] })
        if ($lack.Count) { $list += New-Check 'plugins' 'Plugins (claude-mem, superpowers, karpathy)' 'NOT YET' ('missing: ' + ($lack -join ', ')) 'Run the setup again and answer Y at the question about extra tools.' }
        else { $list += New-Check 'plugins' 'Plugins (claude-mem, superpowers, karpathy)' 'OK' 'all installed.' }
    }
    # By hand
    $ext = [string]$State.extension
    if (-not $ext -and (Test-ExtensionSeen 0)) { $ext = 'seen' }
    $extFix = 'Open "Check Relay" in the Start menu and say Y to the browser extension steps. The folder to load is ' + (Join-Path $Target 'ext') + '.'
    if ($ext -eq 'seen') { $list += New-Check 'extension' 'Browser extension (by hand)' 'OK' 'Relay saw it working.' }
    elseif ($ext -eq 'done') { $list += New-Check 'extension' 'Browser extension (by hand)' 'OK' 'you said it is done. Relay could not see it yet.' }
    else { $list += New-Check 'extension' 'Browser extension (by hand)' 'NOT YET' 'not loaded in the browser yet.' $extFix }
    $prof = [string]$State.profile
    $profSeen = Test-ProfileSeen
    $profFix = 'Open "Check Relay" in the Start menu and say Y to the Profile text step. The text is in ' + (Join-Path $Target 'Chat-Tab-Instructions.txt') + '.'
    if ($profSeen -eq 'match') { $list += New-Check 'profile' 'Profile text in Claude (by hand)' 'OK' 'Relay saw it in your Claude profile.' }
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

function Get-Verdict($List, [bool]$Stopped = $false) {
    # @{ Line; Code }. The one line the window ends on.
    $blocking = @($List | Where-Object { $_.Status -eq 'NOT YET' -and $_.Blocking } | ForEach-Object { $_.Label.ToLower() })
    $left = @($List | Where-Object { $_.Status -ne 'OK' -and -not ($_.Status -eq 'NOT YET' -and $_.Blocking) } | ForEach-Object { $_.Label.ToLower() })
    if ($blocking.Count) {
        $what = (@($List | Where-Object { $_.Status -eq 'NOT YET' -and $_.Blocking } | ForEach-Object { $_.Label }) -join ', ')
        return @{ Line = ('Relay is NOT fully installed: ' + $what + '. Fix the lines marked NOT YET above (the "To fix" line says how), then run the setup again; what is done is kept.'); Code = 1 }
    }
    if ($left.Count) {
        $what = (@($List | Where-Object { $_.Status -ne 'OK' } | ForEach-Object { $_.Label }) -join ', ')
        return @{ Line = ('Relay is installed. Still to do or not tested: ' + $what + '. Open "Check Relay" in the Start menu to finish them. You can close this window.'); Code = 0 }
    }
    return @{ Line = 'Relay is installed. You can close this window.'; Code = 0 }
}
