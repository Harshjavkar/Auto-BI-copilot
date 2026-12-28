$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location (Join-Path $root "backend")

$python = "python"
if (Test-Path ".venv\Scripts\python.exe") {
    & .venv\Scripts\python.exe --version 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { $python = ".venv\Scripts\python.exe" }
}
$failed = $false

function Invoke-Check {
    param([string]$Name, [string[]]$CmdArgs)
    Write-Host ""
    Write-Host "=== $Name ==="
    & $python -m @CmdArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Host ">>> $Name FAILED (exit $LASTEXITCODE)"
        $script:failed = $true
    } else {
        Write-Host ">>> $Name OK"
    }
}

Invoke-Check "ruff check" @("ruff", "check", ".")
Invoke-Check "ruff format --check" @("ruff", "format", "--check", ".")
Invoke-Check "pyright" @("pyright")
# Each test file runs in one of four processes.
Invoke-Check "pytest -m not live -q" @("pytest", "-m", "not live", "-q", "-n", "4", "--dist", "loadfile")

Write-Host ""
if ($failed) {
    Write-Host "CHECK FAILED"
    exit 1
} else {
    Write-Host "ALL CHECKS PASSED"
    exit 0
}
