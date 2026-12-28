# Phase gate: every automated check, against real processes. Needs ports 3000 and 8000 free.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
$results = [ordered]@{}

function Invoke-Step {
    param([string]$Name, [string]$Folder, [scriptblock]$Command)
    Write-Host ""
    Write-Host "##### $Name #####"
    Push-Location (Join-Path $root $Folder)
    & $Command
    $results[$Name] = ($LASTEXITCODE -eq 0)
    Pop-Location
}

Invoke-Step "Backend checks" "scripts" { powershell -NoProfile -ExecutionPolicy Bypass -File check.ps1 }
Invoke-Step "Black-box API (G1-G16)" "verification" { & $python -m pytest -q -s test_api.py }
Invoke-Step "Frontend checks" "frontend" { npm run check }
Invoke-Step "Browser tests (G17)" "frontend" { npm run e2e }

Write-Host ""
$results.GetEnumerator() | ForEach-Object {
    Write-Host ("{0,-26} {1}" -f $_.Key, $(if ($_.Value) { "PASS" } else { "FAIL" }))
}
if ($results.Values -contains $false) { Write-Host "GATE FAILED"; exit 1 }
Write-Host "GATE PASSED"
exit 0
