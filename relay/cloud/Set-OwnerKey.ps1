# Makes the owner's key for the shared-learning Worker and sets it as the Worker secret OWNER_KEY.
# The owner's PC has no activation, so this key is its proof. Run it once, by hand, from this folder:
#   powershell -ExecutionPolicy Bypass -File .\Set-OwnerKey.ps1
# What it does: makes a random key, sends it to Cloudflare through wrangler's standard input (profile relay-invite),
# and only when that worked saves it in ..\data\learning_owner.key. The key is never printed. That file stays in
# data\ and never goes into the friend pack. Running it again makes a new key and replaces both.
# It does not deploy the Worker: the secret is picked up by the Worker that is deployed (or already live).
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$data = Join-Path (Split-Path -Parent $PSScriptRoot) "data"
$file = Join-Path $data "learning_owner.key"
$next = "$file.new"
New-Item -ItemType Directory -Force -Path $data | Out-Null

# 32 random bytes as URL-safe text (43 characters of A-Z a-z 0-9 - _)
$bytes = New-Object byte[] 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes)
$rng.Dispose()
$key = [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")

try {
    [System.IO.File]::WriteAllText($next, $key, (New-Object System.Text.UTF8Encoding($false)))
    & icacls $next /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null

    $key | npx --yes wrangler secret put OWNER_KEY --profile relay-invite
    if ($LASTEXITCODE -ne 0) { throw "wrangler could not set the secret (exit code $LASTEXITCODE). Nothing was saved." }

    Move-Item -LiteralPath $next -Destination $file -Force
    Write-Host "OWNER_KEY is set on the Worker and saved in $file (not shown)."
}
finally {
    $key = $null
    if (Test-Path -LiteralPath $next) { Remove-Item -LiteralPath $next -Force }
}
