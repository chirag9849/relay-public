<#
Read-only probe for the Chat tab capture (ChatCapture.ps1). Run it once by hand while the Claude desktop app shows a
finished chat on the Chat tab:  powershell -ExecutionPolicy Bypass -File Probe-ChatCapture.ps1
It prints counts, kinds, class names and text LENGTHS only: no message text, no chat title, no element name except
the few button labels it is looking for. Nothing is written to disk, nothing is clicked or sent.
It answers: are the messages found (Groups named "Message N of M" with a "You said" / "Claude responded" heading)? Is there
one Document with the page address (and is that address a plain /chat/<id>)? Which Stop / Copy / Retry / incognito
buttons exist? How many elements does the window have (capture_max_nodes)?
#>
param([string]$ProcessName = 'claude')
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$AE = [System.Windows.Automation.AutomationElement]
$CT = [System.Windows.Automation.ControlType]
$TS = [System.Windows.Automation.TreeScope]
$PC = [System.Windows.Automation.PropertyCondition]

$h = [IntPtr]::Zero
foreach ($p in [System.Diagnostics.Process]::GetProcessesByName($ProcessName)) { if ($p.MainWindowHandle -ne [IntPtr]::Zero) { $h = $p.MainWindowHandle; break } }
if ($h -eq [IntPtr]::Zero) { Write-Host "No window found for process '$ProcessName'."; exit 1 }
$root = $AE::FromHandle($h)

$cr = New-Object System.Windows.Automation.CacheRequest
foreach ($pr in @($AE::ControlTypeProperty, $AE::ClassNameProperty, $AE::NameProperty)) { $cr.Add($pr) }
$act = $cr.Activate()
try { $all = @($root.FindAll($TS::Descendants, [System.Windows.Automation.Condition]::TrueCondition) | ForEach-Object { $_ }) } finally { $act.Dispose() }
Write-Host ('elements in the window: ' + $all.Count)

Write-Host 'by control type:'
$all | Group-Object { $_.Cached.ControlType.ProgrammaticName } | Sort-Object Count -Descending | Select-Object -First 12 |
    ForEach-Object { Write-Host ('  ' + $_.Name + ': ' + $_.Count) }

Write-Host 'class-name tokens that start with "font-" (counts):'
$tok = @{}
foreach ($e in $all) { foreach ($t in ([string]$e.Cached.ClassName -split '\s+')) { if ($t -like 'font-*') { $tok[$t] = 1 + [int]$tok[$t] } } }
$tok.GetEnumerator() | Sort-Object Value -Descending | Select-Object -First 15 | ForEach-Object { Write-Host ('  ' + $_.Key + ': ' + $_.Value) }

$rows = @($all | Where-Object { $_.Cached.ControlType -eq $CT::Group -and ([string]$_.Cached.Name) -match '^Message \d+ of \d+$' })
Write-Host ('message rows: ' + $rows.Count)
foreach ($m in ($rows | Select-Object -Last 4)) {
    $texts = @($m.FindAll($TS::Descendants, $PC::new($AE::ControlTypeProperty, $CT::Text)) | ForEach-Object { $_ })
    $head = 'no known heading'
    foreach ($t in $texts) { if (([string]$t.Current.ClassName) -match 'sr-only') { if ($t.Current.Name -match '^(You said|Claude responded|Claude said)') { $head = $Matches[1] }; break } }
    $len = 0; foreach ($t in $texts) { $len += ([string]$t.Current.Name).Length }
    Write-Host ('  ' + $m.Cached.Name + ': ' + $head + ', ' + $texts.Count + ' Text elements, ' + $len + ' characters')
}

$docs = @($all | Where-Object { $_.Cached.ControlType -eq $CT::Document })
Write-Host ('Document elements: ' + $docs.Count)
foreach ($d in $docs) {
    try {
        $v = [string]($d.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)).Current.Value
        $kind = 'other'
        if ($v -match '^https://claude\.ai/chat/[0-9a-f-]{8,}/?$') { $kind = 'plain chat address' }
        elseif ($v -match '^https://claude\.ai/new/?$') { $kind = 'new chat address' }
        elseif ($v -match '^https?://') { $kind = 'web address with something extra (' + $(if ($v.Contains('?')) { 'has a query' } else { 'no query' }) + ')' }
        Write-Host ('  value: ' + $kind + ', length ' + $v.Length)
    } catch { Write-Host '  no value pattern' }
}

Write-Host 'buttons that matter (names shown only when they match):'
$rx = '^(Stop( response)?|Copy|Retry|Give (positive|negative) feedback|Edit)$|(?i)incognito|temporary chat|^(thought process|thinking|thought for|extended thinking|searched the web|searching the web|web search|used \d+ tools?|ran (code|a command))'
$names = @{}
foreach ($e in $all) { if ($e.Cached.ControlType -eq $CT::Button -and ([string]$e.Cached.Name) -match $rx) { $n = [string]$e.Cached.Name; $names[$n] = 1 + [int]$names[$n] } }
if ($names.Count -eq 0) { Write-Host '  none' }
$names.GetEnumerator() | ForEach-Object { Write-Host ('  "' + $_.Key + '": ' + $_.Value) }
