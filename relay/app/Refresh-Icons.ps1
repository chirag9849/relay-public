<#
  Makes Relay's shortcuts show the CURRENT Relay icon (13 Dec 2026).

  Windows keeps the picture of a shortcut's icon in its icon cache, filed under the icon file's name. An update that
  replaces app\relay.ico under the same name therefore left the old picture on the Desktop and in the Start menu, and
  nothing told Explorer to look again. This script:
    1. copies app\relay.ico to app\relay-<first 8 characters of its SHA-256>.ico (a new name whenever the picture changes)
       and removes the older copies,
    2. points Relay's own "Relay" shortcuts (Desktop and Start menu: only those that run Relay's files in -Target) at that copy,
    3. tells Explorer the icons changed (SHChangeNotify, then ie4uinit.exe -show, which rebuilds the shell's icon cache).
  It creates no shortcut, deletes nothing but the older copies of the icon, and never fails the caller: it always exits 0.
  Run by Install-Relay.ps1 after its shortcuts step, and by icon_refresh.py when the server starts after the icon changed.
  -NoNotify: tests only, no call to Explorer or ie4uinit.
#>
[CmdletBinding()]
param(
    [string]$Target = '',          # the Relay folder (default: the folder above this one)
    [string]$DesktopDir = '',      # default: his Desktop
    [string]$StartMenuDir = '',    # default: his Start menu programs
    [switch]$NoNotify
)

$ErrorActionPreference = 'Stop'
try {
    if (-not $Target) { $Target = Split-Path -Parent $PSScriptRoot }
    $Target = [IO.Path]::GetFullPath($Target)
    $ico = Join-Path $Target 'app\relay.ico'
    if (-not (Test-Path -LiteralPath $ico)) { Write-Output 'ICONS: there is no app\relay.ico here, nothing to do'; exit 0 }
    if (-not $DesktopDir) { $DesktopDir = [Environment]::GetFolderPath('Desktop') }
    if (-not $StartMenuDir) { $StartMenuDir = [Environment]::GetFolderPath('Programs') }

    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::OpenRead($ico)
    try { $hash = (($sha.ComputeHash($stream) | ForEach-Object { $_.ToString('x2') }) -join '').Substring(0, 8) } finally { $stream.Dispose(); $sha.Dispose() }
    $appDir = Join-Path $Target 'app'
    $versioned = Join-Path $appDir ('relay-' + $hash + '.ico')
    if (-not (Test-Path -LiteralPath $versioned)) { Copy-Item -LiteralPath $ico -Destination $versioned -Force }
    foreach ($old in @(Get-ChildItem -LiteralPath $appDir -Filter 'relay-*.ico' -File -ErrorAction SilentlyContinue)) {
        if ($old.FullName -ne $versioned) { try { Remove-Item -LiteralPath $old.FullName -Force } catch { } }
    }

    $needle = $Target.TrimEnd('\') + '\'
    # through the Unicode shell interface (ShellLink.ps1, 14 Dec 2026): a folder name outside the ANSI code page reads
    # back as "?" through WScript.Shell, so a Relay shortcut would not be recognised as Relay's own
    $slp = Join-Path $PSScriptRoot 'ShellLink.ps1'
    if (Test-Path -LiteralPath $slp) { . $slp } else { function Get-RelayLink([string]$Path) { return (New-Object -ComObject WScript.Shell).CreateShortcut($Path) } }
    $changed = 0
    foreach ($dir in @($DesktopDir, $StartMenuDir)) {
        $path = Join-Path $dir 'Relay.lnk'
        if (-not (Test-Path -LiteralPath $path)) { continue }
        try {
            $lnk = Get-RelayLink $path
            $own = $false
            foreach ($t in @($lnk.TargetPath, $lnk.Arguments)) {
                if ($t -and $t.IndexOf($needle, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $own = $true }
            }
            if (-not $own) { continue }           # someone else's shortcut with the same name: left alone
            $want = $versioned + ',0'
            if ($lnk.IconLocation -ne $want) { $lnk.IconLocation = $want; $lnk.Save(); $changed++ }
        } catch { Write-Output ('ICONS: could not update ' + $path + ' (' + $_.Exception.Message + ')') }
    }

    if (-not $NoNotify) {
        try {
            Add-Type -Namespace RelayIcons -Name Shell -MemberDefinition '[System.Runtime.InteropServices.DllImport("shell32.dll")] public static extern void SHChangeNotify(int eventId, uint flags, System.IntPtr item1, System.IntPtr item2);'
            [RelayIcons.Shell]::SHChangeNotify(0x08000000, 0, [IntPtr]::Zero, [IntPtr]::Zero)       # SHCNE_ASSOCCHANGED
        } catch { }
        try {
            $exe = Join-Path $env:WINDIR 'System32\ie4uinit.exe'
            if (Test-Path -LiteralPath $exe) {
                $p = Start-Process -FilePath $exe -ArgumentList '-show' -WindowStyle Hidden -PassThru
                if (-not $p.WaitForExit(20000)) { try { $p.Kill() } catch { } }
            }
        } catch { }
    }
    Write-Output ('ICONS: refreshed (' + $changed + ' shortcut(s) changed, icon ' + $hash + ')')
} catch {
    Write-Output ('ICONS: not refreshed (' + $_.Exception.Message + ')')
}
exit 0
