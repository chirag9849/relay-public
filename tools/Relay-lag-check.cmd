@echo off
title Relay lag check
set "RELAY_LAG_SELF=%~f0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$t=[IO.File]::ReadAllText($env:RELAY_LAG_SELF); iex $t.Substring($t.LastIndexOf('#'+'BELOW#')+7)"
echo.
pause
exit /b
#BELOW#
$ErrorActionPreference = 'SilentlyContinue'
$seconds = 300
$out = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Relay-lag.txt'
$L = New-Object Collections.Generic.List[string]
function Add($t) { foreach ($x in @($t)) { [void]$L.Add([string]$x) } }
function Clean($t) {
    $t = [string]$t
    $t = $t -replace [regex]::Escape($env:USERPROFILE), '~' -replace '(?i)[A-Z]:[\\/]+Users[\\/]+[^\\/\s"]+', '~'
    foreach ($n in $env:USERNAME, $env:COMPUTERNAME) { if ($n.Length -ge 3) { $t = $t -replace ('(?i)\b' + [regex]::Escape($n) + '\b'), '(name)' } }
    $t = $t -replace '(sk-ant|gsk_|AIza|sk-or)[A-Za-z0-9_\-]{6,}', '(hidden)' -replace '[\w.+-]+@[\w-]+\.[\w.]+', '(hidden)'
    return $t
}
# what a process is, by its command line; only this name goes into the file, never the command line itself
function Label($name, $cmd) {
    if ($cmd -match 'DeskHelper\.ps1') { return 'Relay model picker (desk helper)' }
    if ($cmd -match 'relay\S*[\\/]server\.py|[\\/]server\.py.*--no-browser') { return 'Relay server' }
    if ($cmd -match 'mcp_server\.py' -and $cmd -match '(?i)relay') { return 'Relay tools (one per chat)' }
    if ($cmd -match '[\\/]hooks[\\/]+(\w+\.py)') { return 'Hook ' + $Matches[1] }
    if ($cmd -match '(?i)chroma') { return 'claude-mem search (chroma)' }
    if ($cmd -match '(?i)claude-mem|worker-service') { return 'claude-mem worker' }
    $part = $(if ($cmd -match '--extension-process') { ' extensions' } elseif ($cmd -match '--type=(renderer|gpu-process)') { ' ' + $Matches[1] } else { '' })
    if ($name -match '^claude') { return 'Claude' + $part }
    if ($name -eq 'MsMpEng') { return 'Windows Defender' }
    if ($name -match '^ollama|llama') { return 'Ollama (local model)' }
    if ($name -match '^(brave|chrome|msedge|firefox)$') { return 'Browser ' + $name + $part }
    return $name
}

Write-Host ''
Write-Host '  RELAY LAG CHECK' -ForegroundColor Cyan
Write-Host '  It only looks. It changes nothing and sends nothing.'
Write-Host '  Reading this PC first (about 10 seconds)...'

$cs = Get-CimInstance Win32_ComputerSystem; $os = Get-CimInstance Win32_OperatingSystem; $cpu = @(Get-CimInstance Win32_Processor)[0]
$bat = Get-CimInstance Win32_Battery
$cores = [int]$cs.NumberOfLogicalProcessors; if ($cores -lt 1) { $cores = 1 }
Add 'RELAY LAG CHECK 2'
Add ('When: ' + (Get-Date -Format 'yyyy-MM-dd HH:mm'))
Add ('PC: ' + $cs.Manufacturer + ' ' + $cs.Model)
Add ('Processor: ' + $cpu.Name.Trim() + ', ' + $cores + ' threads, now ' + $cpu.CurrentClockSpeed + ' of ' + $cpu.MaxClockSpeed + ' MHz')
Add ('Memory: ' + [math]::Round($cs.TotalPhysicalMemory / 1GB, 1) + ' GB, free at the start ' + [math]::Round($os.FreePhysicalMemory / 1MB, 1) + ' GB')
Add ('Graphics: ' + ((Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }) -join '; '))
Add ('Disk: ' + ((Get-PhysicalDisk | ForEach-Object { [string]$_.MediaType + ' ' + [int]($_.Size / 1GB) + ' GB' }) -join '; ') + ', free on C: ' + [int]((Get-PSDrive C).Free / 1GB) + ' GB')
Add ('Windows: ' + $os.Caption + ' ' + $os.Version)
if ($bat) { Add ('Battery: ' + $bat.EstimatedChargeRemaining + '%, ' + $(if ($bat.BatteryStatus -eq 1) { 'NOT plugged in' } else { 'plugged in' })) }
Add ('Power plan: ' + ((powercfg /getactivescheme) -replace '.*\((.*)\).*', '$1'))
Add ('Claude app: ' + ((Get-AppxPackage *Claude* | ForEach-Object { $_.Version }) -join ', '))

$procs = @(Get-CimInstance Win32_Process)
$relay = ''
foreach ($p in $procs) { if ($p.CommandLine -match '"?([A-Za-z]:[^"]*?)[\\/]+(deskhelper[\\/]+DeskHelper\.ps1|server\.py)') { $relay = $Matches[1]; break } }
if (-not $relay) { foreach ($d in (Join-Path $env:LOCALAPPDATA 'Relay'), (Join-Path $env:USERPROFILE 'Relay')) { if (Test-Path (Join-Path $d 'relay.py')) { $relay = $d; break } } }
Add ''
Add ('Relay folder found: ' + [bool]$relay)
if ($relay) {
    Add ('Relay version: ' + (Get-Content (Join-Path $relay 'pack_version.json') -Raw).Trim())
    foreach ($log in 'data\deskhelper.log', 'data\logs\server.err.log', 'data\server.err.log') {
        $f = Join-Path $relay $log
        if (Test-Path $f) { Add ('--- end of ' + $log); Add (Get-Content $f -Tail 40 | ForEach-Object { $s = Clean $_; $s.Substring(0, [math]::Min(200, $s.Length)) }) }
    }
}
$claude = Join-Path $env:USERPROFILE '.claude'
$set = Get-Content (Join-Path $claude 'settings.json') -Raw | ConvertFrom-Json
Add ''
Add ('Add-ons on in Claude Code: ' + ((@($set.enabledPlugins.PSObject.Properties | Where-Object { $_.Value }) | ForEach-Object { $_.Name }) -join ', '))
$old = @(Get-ChildItem (Join-Path $claude 'projects') -Recurse -File -Filter *.jsonl)
Add ('Old Claude Code chats: ' + $old.Count + ' files, ' + [int](($old | Measure-Object Length -Sum).Sum / 1MB) + ' MB, biggest ' + [int](($old | Measure-Object Length -Maximum).Maximum / 1MB) + ' MB')
$mem = Join-Path $env:USERPROFILE '.claude-mem'
if (Test-Path $mem) { Add ('claude-mem data: ' + [int]((Get-ChildItem $mem -Recurse -File | Measure-Object Length -Sum).Sum / 1MB) + ' MB') }

# Asks the open windows ten times a second "are you there?" (WM_NULL) and keeps the longest wait: a frozen window answers late.
Add-Type -TypeDefinition @'
using System; using System.Collections.Generic; using System.Diagnostics; using System.Runtime.InteropServices; using System.Threading;
public static class Freeze {
    [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr h, uint m, IntPtr w, IntPtr l, uint f, uint ms, out IntPtr r);
    static readonly Dictionary<string, long> worst = new Dictionary<string, long>();
    public static void Watch(string name, string label) {
        var t = new Thread(() => {
            IntPtr h = IntPtr.Zero; var look = Stopwatch.StartNew(); bool first = true;
            while (true) {
                try {
                    if (first || look.ElapsedMilliseconds > 5000) {
                        first = false; look.Restart(); h = IntPtr.Zero;
                        foreach (var p in Process.GetProcessesByName(name)) if (p.MainWindowHandle != IntPtr.Zero) { h = p.MainWindowHandle; break; }
                    }
                    if (h != IntPtr.Zero) {
                        IntPtr r; var s = Stopwatch.StartNew(); SendMessageTimeout(h, 0, IntPtr.Zero, IntPtr.Zero, 0, 5000, out r); long ms = s.ElapsedMilliseconds;
                        lock (worst) { long w; if (!worst.TryGetValue(label, out w) || ms > w) worst[label] = ms; }
                    }
                } catch (Exception) { }
                Thread.Sleep(100);
            }
        });
        t.IsBackground = true; t.Start();
    }
    public static string Take() {
        var o = new List<string>();
        lock (worst) { foreach (var k in worst) if (k.Value >= 50) o.Add(k.Key + " " + k.Value + " ms"); worst.Clear(); }
        return string.Join(", ", o.ToArray());
    }
}
'@
foreach ($w in @('claude', 'Claude'), @('chrome', 'Chrome'), @('msedge', 'Edge'), @('brave', 'Brave'), @('explorer', 'Windows')) { [Freeze]::Watch($w[0], $w[1]) }

Write-Host ''
Write-Host '  NOW: use Claude for the next 5 minutes, the way you do when it lags.' -ForegroundColor Yellow
Write-Host '  Send at least 5 messages. Leave this window open.' -ForegroundColor Yellow
Write-Host ''

$label = @{}; foreach ($p in $procs) { $label[[int]$p.ProcessId] = Label ([IO.Path]::GetFileNameWithoutExtension($p.Name)) $p.CommandLine }
$last = @{}; foreach ($p in Get-Process) { $last[$p.Id] = $p.TotalProcessorTime.TotalSeconds }
$sum = @{}; $time = New-Object Collections.Generic.List[string]
$watch = [Diagnostics.Stopwatch]::StartNew(); $before = 0.0
while ($watch.Elapsed.TotalSeconds -lt $seconds) {
    Start-Sleep -Milliseconds 1000
    $all = @(Get-Process); $at = $watch.Elapsed.TotalSeconds; $gap = $at - $before; $before = $at
    if (@($all | Where-Object { -not $label.ContainsKey($_.Id) }).Count) {
        foreach ($p in Get-CimInstance Win32_Process) { if (-not $label.ContainsKey([int]$p.ProcessId)) { $label[[int]$p.ProcessId] = Label ([IO.Path]::GetFileNameWithoutExtension($p.Name)) $p.CommandLine } }
    }
    $cpuBy = @{}; $mbBy = @{}; $nBy = @{}
    foreach ($p in $all) {
        if ($p.Id -eq 0) { continue }
        $n = $label[$p.Id]; if (-not $n) { $n = $p.ProcessName }
        if ($p.Id -eq $PID) { $n = 'this check' }
        $t = $p.TotalProcessorTime.TotalSeconds
        $was = $(if ($last.ContainsKey($p.Id)) { $last[$p.Id] } else { 0 })
        $cpuBy[$n] += [math]::Max(0, $t - $was) / $gap / $cores * 100
        $mbBy[$n] += $p.PrivateMemorySize64 / 1MB; $nBy[$n] += 1
        $last[$p.Id] = $t
    }
    $free = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1KB)
    $pages = (Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory).PagesPersec
    $disk = (Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter "Name='_Total'").PercentDiskTime
    $froze = [Freeze]::Take()
    $total = ($cpuBy.Values | Measure-Object -Sum).Sum
    $top = ($cpuBy.GetEnumerator() | Sort-Object Value -Descending | Select-Object -First 4 | Where-Object { $_.Value -ge 1 } | ForEach-Object { $_.Key + ' ' + [int]$_.Value + '%' }) -join ', '
    [void]$time.Add(('{0,4}s  cpu {1,3}%  free {2,6} MB  paging {3,6}/s  disk {4,3}%  {5}' -f [int]$at, [int]$total, $free, $pages, $disk, $top) + $(if ($froze) { '  FROZE: ' + $froze }))
    foreach ($n in $cpuBy.Keys) {
        if (-not $sum.ContainsKey($n)) { $sum[$n] = @{ c = 0.0; m = 0.0; mb = 0.0; k = 0 } }
        $s = $sum[$n]; $s.c += $cpuBy[$n] * $gap
        if ($cpuBy[$n] -gt $s.m) { $s.m = $cpuBy[$n] }; if ($mbBy[$n] -gt $s.mb) { $s.mb = $mbBy[$n] }; if ($nBy[$n] -gt $s.k) { $s.k = $nBy[$n] }
    }
    Write-Host ("`r  " + [math]::Max(0, [int]($seconds - $at)) + ' seconds left   ') -NoNewline
}
Add ''
Add 'WHO USED WHAT (processor: percent of the whole PC; the 30 biggest)'
Add ('{0,-36} {1,5} {2,8} {3,8} {4,9}' -f 'name', 'count', 'cpu avg', 'cpu max', 'memory MB')
$sum.GetEnumerator() | Sort-Object { $_.Value.c * 20 / $seconds + $_.Value.mb / 50 } -Descending | Select-Object -First 30 | ForEach-Object {
    Add ('{0,-36} {1,5} {2,8:N1} {3,8:N1} {4,9:N0}' -f (Clean $_.Key), $_.Value.k, ($_.Value.c / $watch.Elapsed.TotalSeconds), $_.Value.m, $_.Value.mb)
}
Add ''
Add 'SECOND BY SECOND'
Add $time
[IO.File]::WriteAllLines($out, $L, (New-Object Text.UTF8Encoding($false)))
Write-Host ''
Write-Host ''
Write-Host '  Done. The file "Relay-lag.txt" is on your Desktop. Please send it back.' -ForegroundColor Green
Start-Process explorer.exe ('/select,"' + $out + '"')
