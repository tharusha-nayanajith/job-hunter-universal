param(
    [int]$Port = 8787
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path "web\dist\index.html")) {
    Write-Host "Building web UI (first run)..."
    Push-Location "web"
    npm install
    npm run build
    Pop-Location
}

$env:JOB_HUNTER_PORT = "$Port"
Write-Host "Starting Job Hunter Universal at http://127.0.0.1:$Port"
python server.py
