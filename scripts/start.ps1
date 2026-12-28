# Start the backend and the frontend together. Ctrl+C stops both.
param([switch]$NoBrowser)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root "backend"
$frontend = Join-Path $root "frontend"
$python = Join-Path $backend ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) { Write-Host "The backend is not installed yet. See Setup in README.md."; exit 1 }
if (-not (Test-Path (Join-Path $frontend "node_modules"))) { Write-Host "The frontend is not installed yet. See Setup in README.md."; exit 1 }
foreach ($port in 8000, 3000) {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
        Write-Host "Port $port is already in use. Is the app running in another window?"
        exit 1
    }
}
if (-not (Test-Path (Join-Path $root "data\samples\orders.csv"))) {
    & $python (Join-Path $root "scripts\make_sample_data.py")
}
# Only says whether a key is there. The key itself is never shown.
$envFile = Join-Path $backend ".env"
$line = if (Test-Path $envFile) { Select-String -Path $envFile -Pattern "^\s*NVIDIA_API_KEY\s*=\s*[^\s#*]+\s*$" }
if (-not $line -and -not $env:NVIDIA_API_KEY) {
    Write-Host "No NVIDIA_API_KEY in backend\.env: the Ask tab will not answer. Everything else works."
}

$started = @()
try {
    $started += Start-Process $python -ArgumentList "-m uvicorn app.main:app --port 8000" -WorkingDirectory $backend -NoNewWindow -PassThru
    $started += Start-Process cmd.exe -ArgumentList "/d /c npm run dev" -WorkingDirectory $frontend -NoNewWindow -PassThru
    $deadline = (Get-Date).AddSeconds(90)
    foreach ($url in "http://127.0.0.1:8000/health", "http://localhost:3000") {
        while ($true) {
            try { Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 30 | Out-Null; break } catch {
                if ($started | Where-Object { $_.HasExited }) { throw "A server stopped. Read the messages above." }
                if ((Get-Date) -gt $deadline) { throw "No answer from $url after 90 seconds." }
                Start-Sleep -Milliseconds 500
            }
        }
    }
    Write-Host ""
    Write-Host "Auto-BI Copilot is ready: http://localhost:3000   (Ctrl+C stops it)"
    if (-not $NoBrowser) { Start-Process "http://localhost:3000" }
    while (-not ($started | Where-Object { $_.HasExited })) { Start-Sleep -Seconds 1 }
    Write-Host "A server stopped, so the other one is stopped too."
} finally {
    foreach ($process in $started) {
        if (-not $process.HasExited) { taskkill /PID $process.Id /T /F 2>$null | Out-Null }
    }
}
