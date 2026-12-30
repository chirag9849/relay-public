<#
Chat tab turn capture for the Relay desk helper (rules 126 and 196: on for everyone). Off: "capture_chat": false in
config.json. A parse error here only turns capture off.

The page (claude.ai, checked in Brave and, for UI Automation, on a copy of its structure in a Chromium window, 30 Nov
2026): each message is a Group named "Message N of M" (only the few near the screen exist). Its first Text, of class
sr-only, starts "You said" or "Claude responded". A reply may then hold a Group of class group/status-line (the thinking
or tool line, with a button that opens it), the answer, and a ToolBar (Copy, Retry). A file is a Group of class group/tile.

What it does: when the Chat tab's message box empties (a message was sent while the helper was watching) it waits for
the reply to finish (a new Copy/Retry button, no Stop button, the text unchanged for capture_stable_ms), reads the last
message and the reply (and up to 6000 characters before them) through UI Automation, and posts them once to the
local server (POST /chat_turn, surface "desktop"). Read only: it never clicks, types or sends anything else.

Unsure means nothing is sent: the page address is not exactly https://claude.ai/chat/<id> (a new chat must have been
on https://claude.ai/new), the chat changed since the send, a button named like "incognito" is on screen, the message
read back is not the one typed, a thinking or tool part is open, Relay is paused, the server is not on this PC, or
anything threw. The text is held in memory only; the log gets reasons, never text. The server drops private text and
keeps judged text 3 days at most (chat_capture.py).

Known gaps: a message with only a file and no words; a file attached after the last pick may not be seen (then the
server judges a reply without the file: the unread flag is set whenever the draft was not the last one picked for, or a
file tile or "Pasted" block shows in the message).

The Code tab (29 Dec 2026, his app): a message is a Group "Message N" ("Currently streaming message" while Claude writes) in the
Group "Chat messages", and a long one goes on in the Groups after it. Its words are inside class group/message-row, a tool's line and
output in group/status and group/output, and a ToolBar closes a finished one. Only Humanize reads it (Read-FeedAnswer).
#>

$script:cap = $null          # the turn being waited for: @{ prompt; at; url; model; effort; shown; tokens; unread; base; seen; checkAt; sig; sigAt }
$script:capDraft = ''        # the last non-empty draft: what was in the box when it emptied
$script:capSent = @{}        # turn ids already posted (memory only)

$capDefaults = @{ capture_row_rx = '^Message (\d+) of (\d+)$'; capture_user_rx = '^You said\b'; capture_reply_rx = '^Claude (responded|said)\b'
                  capture_skip_class_rx = '(^|\s)sr-only(\s|$)'; capture_status_class_rx = '(^|\s)group/(status(-line)?|output)(\s|$)'
                  capture_file_class_rx = '(^|\s)group/tile(\s|$)'; capture_stop_rx = '^Stop( response)?$'
                  capture_private_rx = '(?i)incognito|temporary chat'
                  capture_block_rx = '(?i)^(thought process|thinking\b|thought for\b|extended thinking|searched the web|searching the web|web search|used \d+ tools?|used (a|an|the) [^.]{0,40}tool|ran (code|a command|\d+ commands?)|running (code|a command))'
                  capture_url_rx = '^https://claude\.ai/chat/([0-9a-f-]{8,})/?$'
                  capture_stable_ms = 3000; capture_max_nodes = 20000 }
foreach ($k in $capDefaults.Keys) { if (-not $cfg.ContainsKey($k)) { $cfg[$k] = $capDefaults[$k] } }

function Skip-Capture([string]$why) {
    $script:cap = $null
    Write-Log ('chat capture: nothing sent (' + $why + ')')
}

function Get-Sha256Hex([string]$s) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { $b = $sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($s)) } finally { $sha.Dispose() }
    return (-join ($b | ForEach-Object { $_.ToString('x2') }))
}

# At most max characters: the start (a third) and the end, as the extension and the judge clip.
function Limit-Middle([string]$s, [int]$max) {
    if ($s.Length -le $max) { return $s }
    $head = [int][Math]::Floor($max / 3)
    return $s.Substring(0, $head) + "`n[middle shortened]`n" + $s.Substring($s.Length - ($max - $head))
}

# Same words in the box and in the sent message (the page may drop markdown marks and line breaks): ext/content.js sameWords.
function Get-Squeezed([string]$s, [string]$rx) {
    $t = [regex]::Replace($s, $rx, '')
    if ($t.Length -gt 200) { $t = $t.Substring(0, 200) }
    return $t
}
function Test-SameWords([string]$a, [string]$b) {
    $ta = Get-Squeezed $a '\s+'
    if ($ta -and $ta -ceq (Get-Squeezed $b '\s+')) { return $true }
    $la = Get-Squeezed $a '[^\p{L}]+'
    return ($la.Length -ge 8 -and $la -ceq (Get-Squeezed $b '[^\p{L}]+'))
}

# The page address: the one claude.ai chat (or new chat) address among the Documents; the app keeps other pages open in the
# same window. '' when there is none, or more than one.
function Get-CaptureUrl {
    try {
        $urls = @()
        foreach ($doc in @($script:root.FindAll($TS::Descendants, $PC::new($AE::ControlTypeProperty, $CT::Document)) | ForEach-Object { $_ })) {
            try {
                $v = [string]($doc.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)).Current.Value
                if ((Get-CaptureChatId $v) -or $v -match '^https://claude\.ai/new/?$') { $urls += $v }
            } catch { }
        }
        $urls = @($urls | Select-Object -Unique)
        if ($urls.Count -eq 1) { return [string]$urls[0] }
    } catch { }
    return ''
}

function Get-CaptureChatId([string]$url) {
    $m = [regex]::Match($url, [string]$cfg.capture_url_rx, 'IgnoreCase')
    if ($m.Success) { return $m.Groups[1].Value.ToLower() }
    return $null
}

# @{ stop; private } from the buttons on screen, or $null when they could not be read. Send stands where Stop was while a draft waits: the
# app's screen-reader text still says that Claude answers.
$script:signText = 'Claude is responding'
$script:stopCond = [System.Windows.Automation.OrCondition]::new((New-Named $CT::Button @('Stop', 'Stop response') @('incognito', 'temporary chat')),
    [System.Windows.Automation.AndCondition]::new($PC::new($AE::ControlTypeProperty, $CT::Text), $PC::new($AE::NameProperty, $script:signText)))
function Read-CaptureButtons {
    $res = @{ stop = $false; private = $false }
    try {
        foreach ($e in (Find-Cached $TS::Descendants $script:stopCond @($AE::NameProperty))) {
            $n = [string]$e.Cached.Name
            if ($n -match [string]$cfg.capture_stop_rx -or $n -ceq $script:signText) { $res.stop = $true }
            if ($n -match [string]$cfg.capture_private_rx) { $res.private = $true }
        }
    } catch { return $null }
    return $res
}

# The message rows on the page in order, @{ n; of; el }. $null when they could not be read.
function Get-CaptureRows {
    try {
        $out = @()
        foreach ($e in (Find-Cached $TS::Descendants (New-Named $CT::Group @() @('Message ')) @($AE::NameProperty))) {
            $m = [regex]::Match([string]$e.Cached.Name, [string]$cfg.capture_row_rx)
            if ($m.Success) { $out += @{ n = [int]$m.Groups[1].Value; of = [int]$m.Groups[2].Value; el = $e } }
        }
        return ,@($out | Sort-Object { $_.n })
    } catch { return $null }
}

# One row: @{ who = 'user' | 'claude' | ''; text; files (file tiles and "Pasted" blocks); open (a thinking or tool part is
# unfolded, or a block this does not know) }. Left out of the text: the screen-reader heading, buttons, the action row, the
# thinking or tool line and file tiles. $null when it could not be read or is too big.
# Read in the raw view: the control view leaves out words in lists, tables, headings and links (29 Dec 2026).
# $feed: $el is the parts of one Code tab message; only what is in a message-row counts, and @{ bar (it has its action row); end (its
# lowest edge) } are filled in too.
function Read-CaptureRow($el, [bool]$feed = $false) {
    $cr = New-Object System.Windows.Automation.CacheRequest
    foreach ($p in @($AE::NameProperty, $AE::ClassNameProperty, $AE::ControlTypeProperty, $AE::BoundingRectangleProperty)) { $cr.Add($p) }
    $cr.Add([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
    $cr.Add([System.Windows.Automation.ExpandCollapsePattern]::ExpandCollapseStateProperty)
    $cr.TreeScope = $TS::Subtree
    $cr.TreeFilter = [System.Windows.Automation.Automation]::RawViewCondition
    try { $roots = @(@($el) | ForEach-Object { $_.GetUpdatedCache($cr) }) } catch { return $null }
    $res = @{ who = ''; text = ''; files = 0; open = $false; bar = $false; end = 0 }
    $sb = New-Object System.Text.StringBuilder
    $bottom = $null; $left = [int]$cfg.capture_max_nodes
    $stack = New-Object System.Collections.Stack
    for ($i = $roots.Count - 1; $i -ge 0; $i--) { $stack.Push(@($roots[$i], $false, $feed, $false)) }
    while ($stack.Count -gt 0) {
        # quiet: inside a part whose text is not the message; out: not in a message-row yet; line: words stand beside it
        $item = $stack.Pop(); $e = $item[0]; $quiet = $item[1]; $out = $item[2]; $line = $item[3]
        if (--$left -lt 0) { return $null }
        $name = [string]$e.Cached.Name; $cls = [string]$e.Cached.ClassName; $type = $e.Cached.ControlType; $r = $e.Cached.BoundingRectangle
        if (-not $r.IsEmpty -and $r.Bottom -gt $res.end) { $res.end = $r.Bottom }
        if ($type -eq $CT::Button) {
            $o = $null; $state = ''
            if ($e.TryGetCachedPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$o)) { $state = [string]$o.Cached.ExpandCollapseState }
            if ($state -eq 'Expanded' -and ($quiet -or $name -match [string]$cfg.capture_block_rx)) { $res.open = $true }
            if (-not $feed -and $state -ne 'Collapsed' -and $name -match [string]$cfg.capture_block_rx) { $res.open = $true }
            if ($feed -and $line -and -not $quiet -and -not $out -and $name -notmatch '^(Copy|Retry|Edit)\b') { [void]$sb.Append($name) }      # a file's name in a sentence
            continue
        }
        if ($type -eq $CT::ToolBar) { $res.bar = $true; continue }
        if ($type -eq $CT::StatusBar) { continue }
        if ($cls -match [string]$cfg.capture_skip_class_rx) {
            if (-not $res.who) {
                if ($name -match [string]$cfg.capture_user_rx) { $res.who = 'user' }
                elseif ($name -match [string]$cfg.capture_reply_rx) { $res.who = 'claude' }
            }
            continue
        }
        if ($cls -match [string]$cfg.capture_file_class_rx) { $res.files++; continue }
        if ($cls -match [string]$cfg.capture_status_class_rx) { $quiet = $true }
        if ($cls -match '(^|\s)group/message-row(\s|$)' -and $cls -notmatch '(^|\s)group/msg(\s|$)') { $out = $false }      # a project's outer row (group/msg) also holds the time and the date
        if (($type -eq $CT::DataItem -or $type -eq $CT::HeaderItem) -and $null -ne $bottom -and $r.Top -lt $bottom - 2) { [void]$sb.Append("`t") }      # the next cell of the same row
        $kids = @($e.CachedChildren | ForEach-Object { $_ })
        if ($kids.Count -gt 0) {
            $line = [bool]@($kids | Where-Object { $_.Cached.ControlType -eq $CT::Text -and ([string]$_.Cached.Name).Trim() }).Count
            for ($i = $kids.Count - 1; $i -ge 0; $i--) { $stack.Push(@($kids[$i], $quiet, $out, $line)) }
            continue
        }
        if ($quiet -or $out -or -not $name) { continue }
        if ($null -ne $bottom -and -not $r.IsEmpty -and $r.Top -ge $bottom - 2 -and $sb[$sb.Length - 1] -ne "`n") { [void]$sb.Append("`n") }
        if (-not $r.IsEmpty) { $bottom = $r.Bottom }
        [void]$sb.Append($name)
        $m = $null      # a file name is short; on a long paragraph the pattern takes seconds (23 s for 28,800 characters)
        if ($name.Length -le 300) { $m = [regex]::Match($name, [string]$cfg.attach_file_rx, 'IgnoreCase') }
        if (($m -and $m.Success -and $m.Value.Trim().Length -eq $name.Trim().Length) -or $name -match [string]$cfg.pasted_rx) { $res.files++ }
    }
    $res.text = $sb.ToString().Trim()
    return $res
}

# The Code tab's last message, whole: '' unless its start, its action row and the end of the list are all on the page (only the parts near
# the screen are).
function Read-FeedAnswer {
    try {
        $all = @(Find-Cached $TS::Descendants ($PC::new($AE::ControlTypeProperty, $CT::Group)) @($AE::NameProperty) | Where-Object { [string]$_.Cached.Name -match '^Message \d+$|^Currently ' })
        if ($all.Count -eq 0 -or [string]$all[-1].Cached.Name -like 'Currently *') { return '' }
        $walk = [System.Windows.Automation.TreeWalker]::RawViewWalker
        $listEnd = $walk.GetParent($all[-1]).Current.BoundingRectangle.Bottom
        $parts = @(); for ($e = $all[-1]; $e; $e = $walk.GetNextSibling($e)) { $parts += $e }
        $row = Read-CaptureRow $parts $true
        if (-not $row -or $row.who -ne 'claude' -or $row.open -or -not $row.bar) { return '' }
        $below = $(if ($script:page) { $script:page } else { $script:root }).Current.BoundingRectangle.Bottom - $script:composerEl.Current.BoundingRectangle.Top      # the list keeps this much free for the message box
        if ($listEnd - $row.end -gt $below + 120) { return '' }      # he scrolled up: newer messages may follow
        return $row.text
    } catch { return '' }
}

# Called every tick in the Chat tab with the trimmed draft. Never throws out of here: Tick wraps it.
function Update-Capture([string]$d) {
    $now = [DateTime]::Now
    if ($d.Length -gt 0) {
        $script:capDraft = $d
        # typing the next message while a reply is still streaming must not stop that reply from being read
        if (-not $script:cap) { return }
    } elseif ($script:capDraft) {
        # the box emptied: a message was sent (or the text was deleted: then no new reply appears and nothing is sent)
        $draft = $script:capDraft
        $script:capDraft = ''
        $script:cap = $null
        if ($script:paused -or -not $script:cur) { return }
        $base = Get-DoneCount
        if ($base -lt 0) { return }
        $asked = Get-KeyText $script:queried
        $unread = ($draft -ne $asked)
        if ($script:lastAttach -and (($script:lastAttach.attachments -gt 0) -or ($script:lastAttach.pasted_chars -gt 0))) { $unread = $true }
        # the chat's size is the pick's own figure, known only when the full pick was worked out for this very draft
        $tokens = $null; if ($draft -eq $asked -and $script:lastScanInfo) { $tokens = [int]$script:lastScanInfo.tokens }
        $script:cap = @{ prompt = $draft; at = $now; url = (Get-CaptureUrl); model = [string]$script:cur.family; effort = [string]$script:cur.effort
                         shown = $script:sentPick; tokens = $tokens
                         unread = $unread; base = $base; seen = 0; checkAt = $now.AddMilliseconds($RatingPollMs); sig = ''; sigAt = $now }
        return
    }
    $cap = $script:cap
    if (-not $cap -or $now -lt $cap.checkAt) { return }
    # paced by its own cost, as Get-FileSig: a look at a long chat on a slow PC is not repeated every 1.5 s
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    Read-CaptureTurn $cap $now
    $cap.checkAt = [DateTime]::Now.AddMilliseconds([Math]::Max($RatingPollMs, 20 * $sw.ElapsedMilliseconds))
}

# One look for the end of the reply; posts it when it is there.
function Read-CaptureTurn($cap, [DateTime]$now) {
    if (($now - $cap.at).TotalMinutes -gt 10) { Skip-Capture 'took too long'; return }

    # the same chat as at the send, at an address that is exactly a chat
    $url = Get-CaptureUrl
    $chat = Get-CaptureChatId $url
    $chat0 = Get-CaptureChatId ([string]$cap.url)
    if (-not $chat) { Skip-Capture 'page address not a chat'; return }
    if ($chat0 -and $chat0 -ne $chat) { Skip-Capture 'chat changed'; return }
    if (-not $chat0 -and ([string]$cap.url) -notmatch '^https://claude\.ai/new/?$') { Skip-Capture 'new chat not sure'; return }

    # a reply has finished: new action buttons twice in a row, no Stop button
    $n = Get-DoneCount
    if ($n -lt 0) { return }
    if ($n -gt $cap.base) { $cap.seen++ } else { $cap.seen = 0; if ($n -lt $cap.base) { $cap.base = $n } }
    if ($cap.seen -lt 2) { return }
    $b = Read-CaptureButtons
    if (-not $b) { return }
    if ($b.private) { Skip-Capture 'private chat screen'; return }
    if ($b.stop) { $cap.sig = ''; return }

    $rows = Get-CaptureRows
    if ($null -eq $rows) { Skip-Capture 'messages not readable'; return }
    if ($rows.Count -eq 0 -or $rows[$rows.Count - 1].n -ne $rows[$rows.Count - 1].of) { return }     # the end of the chat is not on the page
    # back from the end: the replies, then the message they answer
    $parts = @(); $u = $null
    for ($i = $rows.Count - 1; $i -ge 0; $i--) {
        if ($i -lt $rows.Count - 1 -and $rows[$i].n -ne $rows[$i + 1].n - 1) { break }
        $row = Read-CaptureRow $rows[$i].el
        if ($null -eq $row -or -not $row.who) { Skip-Capture 'a message could not be read'; return }
        if ($row.who -eq 'user') { $u = $row; break }
        if ($row.open) { Skip-Capture 'thinking or tool block in the reply'; return }
        $parts = @($row.text) + $parts
    }
    if (-not $u -or $parts.Count -eq 0) { return }     # no reply on the page (yet): keep waiting
    $lastUser = $i
    $prompt = $u.text
    $reply = (($parts | Where-Object { $_ }) -join "`n").Trim()
    if (-not (Test-SameWords $cap.prompt $prompt)) { Skip-Capture 'message differs from the one typed'; return }
    if (-not $reply) { return }

    # the text must not change for capture_stable_ms
    $sig = Get-Sha256Hex ($prompt + [char]0 + $reply)
    if ($sig -ne $cap.sig) { $cap.sig = $sig; $cap.sigAt = $now; return }
    if (($now - $cap.sigAt).TotalMilliseconds -lt [int]$cfg.capture_stable_ms) { return }

    $ctx = ''
    $i = $lastUser - 1
    while ($i -ge 0 -and $ctx.Length -lt 6000) {
        $row = Read-CaptureRow $rows[$i].el
        if ($null -ne $row -and $row.who -and -not $row.open -and $row.text) {
            $label = 'Claude: '
            if ($row.who -eq 'user') { $label = 'User: ' }
            $ctx = $label + $row.text + "`n`n" + $ctx
        }
        $i--
    }
    $ctx = $ctx.Trim()
    if ($ctx.Length -gt 6000) { $ctx = $ctx.Substring($ctx.Length - 6000) }

    # the model shown at the send; a picker that says otherwise now means unsure
    $model = $cap.model; $effort = $cap.effort
    $cm = Get-CurrentModel
    if (-not $cm -or $cm.family -ne $cap.model) { $model = $null; $effort = $null }
    elseif ($cm.effort -ne $cap.effort) { $effort = $null }
    if (-not $effort) { $effort = $null }

    $script:cap = $null
    $turn = Get-Sha256Hex ($chat + [char]0 + $prompt + [char]0 + $reply)
    if ($script:capSent.ContainsKey($turn)) { return }
    try { if (-not ([Uri]$Server).IsLoopback) { Skip-Capture 'server is not on this PC'; return } } catch { Skip-Capture 'server address'; return }
    $ps = Get-ServerJson '/api/pause'
    if ($ps -and $ps.paused -eq $true) { Skip-Capture 'Relay is paused'; return }
    if ($script:capSent.Count -gt 500) { $script:capSent = @{} }
    $script:capSent[$turn] = $true
    Write-Log 'chat capture: sent'
    $body = @{ surface = 'desktop'; chat = (Get-Sha256Hex $chat); turn = $turn; shown = $cap.shown
               prompt = (Limit-Middle $prompt 40000); reply = (Limit-Middle $reply 80000); context = $ctx
               model = $model; effort = $effort; attachments = @(); unread_attachments = [bool]($cap.unread -or $u.files -gt 0) }
    if ($null -ne $cap.tokens) { $body.chat_tokens = $cap.tokens }
    Post-Async '/chat_turn' $body
}
