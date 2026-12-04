<#
  Start-Relay.ps1: make sure Ollama is running, then start the Relay chat page.

  Double-click Start-Relay.bat, or run in PowerShell:
    .\Start-Relay.ps1                 start Ollama if needed, then Relay (opens the browser)
    .\Start-Relay.ps1 -Port 8766      use another port
    .\Start-Relay.ps1 -NoBrowser      do not open the browser
    .\Start-Relay.ps1 -DryRun         only print what would happen; starts nothing
#>
param(
    [switch]$DryRun,
    [int]$Port = 0,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'

$RelayDir   = $PSScriptRoot
$ModelsRoot = Split-Path -Parent $RelayDir
$OllamaDir  = Join-Path $ModelsRoot 'Ollama'
$OllamaApp  = Join-Path $OllamaDir 'ollama app.exe'
$OllamaExe  = Join-Path $OllamaDir 'ollama.exe'
# Shown only: the model folder is whatever OLLAMA_MODELS says (Ollama's own default when it is not set).
$ModelsDir  = if ($env:OLLAMA_MODELS) { $env:OLLAMA_MODELS } else { "Ollama's default folder" }
$VersionUrl = 'http://127.0.0.1:11434/api/version'

function Write-Step([string]$Text) {
    Write-Host "[relay] $Text"
}

function Test-Ollama {
    try {
        $null = Invoke-RestMethod -Uri $VersionUrl -TimeoutSec 2 -UseBasicParsing
        return $true
    } catch {
        return $false
    }
}

function Wait-Ollama([int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-Ollama) { return $true }
        Start-Sleep -Milliseconds 1000
    }
    return (Test-Ollama)
}

function Find-Python {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike '*WindowsApps*') { return @($cmd.Source) }
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) { return @($py.Source, '-3') }
    if ($cmd) { return @($cmd.Source) }
}

# ---------------------------------------------------------------- Ollama
if ($DryRun) {
    Write-Step 'Dry run: nothing will be started.'
    Write-Step "Relay folder:   $RelayDir"
    Write-Step "Ollama app:     $OllamaApp (exists: $(Test-Path -LiteralPath $OllamaApp))"
    Write-Step "Ollama server:  $OllamaExe (exists: $(Test-Path -LiteralPath $OllamaExe))"
    Write-Step "Model folder:   $ModelsDir (OLLAMA_MODELS for anything started here)"
}

# Rule: the graphics card is used only when asked. So opening the chat does
# not start Ollama: Relay starts it by itself for a Local or Private request, Auto uses the free
# cloud while it is off, and Stop-AI.bat frees the card at once.
if (Test-Ollama) {
    Write-Step 'The local AI (Ollama) is running.'
} else {
    Write-Step 'The local AI is off, so the graphics card is free. It starts by itself when you pick Local or Private.'
}

# ---------------------------------------------------------------- Relay server
# @() keeps a one-item answer as a list (PowerShell would unwrap it to a plain string).
$python = @(Find-Python)
$serverArgs = @('server.py')
if ($Port -gt 0) { $serverArgs += @('--port', "$Port") }
if ($NoBrowser) { $serverArgs += '--no-browser' }

if ($python.Count -eq 0) {
    Write-Step 'Python was not found. Install Python 3 from python.org and tick "Add python.exe to PATH".'
    exit 1
}

$exe = $python[0]
$pyArgs = @()
if ($python.Count -gt 1) { $pyArgs = $python[1..($python.Count - 1)] }
$pyArgs += $serverArgs

if ($DryRun) {
    Write-Step "Would run in ${RelayDir}: `"$exe`" $($pyArgs -join ' ')"
    exit 0
}

Push-Location -LiteralPath $RelayDir
try {
    & $exe @pyArgs
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $code
