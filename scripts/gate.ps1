# Phase gate: every automated check, against real processes. Needs ports 3000, 8000 and 8099 free.
# Checks that do not share a port run at the same time. Full output: the log folder printed below.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
$logs = Join-Path ([IO.Path]::GetTempPath()) ("autobi-gate-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Path $logs | Out-Null
$results = [ordered]@{}

# A laptop that goes to sleep breaks the timing tests. Ends with this process.
Add-Type -Namespace AutoBI -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);'
$null = [AutoBI.Power]::SetThreadExecutionState([uint32]2147483649)  # continuous, system required

foreach ($port in 3000, 8000, 8099) {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
        Write-Host "Port $port is in use. Stop the app first."
        exit 1
    }
}
# The browser tests upload the sample file, which is not stored in git.
if (-not (Test-Path (Join-Path $root "data\samples\orders.csv"))) {
    & $python (Join-Path $root "scripts\make_sample_data.py")
}

function Start-Check {
    param([string]$Name, [string]$Folder, [string]$Command)
    $log = Join-Path $logs (($Name -replace "[^A-Za-z0-9]+", "-") + ".log")
    $process = Start-Process cmd.exe -ArgumentList "/d /s /c `"$Command > `"$log`" 2>&1`"" `
        -WorkingDirectory (Join-Path $root $Folder) -PassThru -WindowStyle Hidden
    $null = $process.Handle  # keeps the exit code readable after the process ends
    [pscustomobject]@{ Name = $Name; Process = $process; Log = $log; Started = Get-Date }
}

function Wait-Checks {
    param($Checks)
    foreach ($check in $Checks) {
        $check.Process.WaitForExit()
        $passed = $check.Process.ExitCode -eq 0
        $results[$check.Name] = $passed
        Write-Host ""
        Write-Host "##### $($check.Name) #####"
        Get-Content $check.Log -Encoding UTF8 -Tail $(if ($passed) { 6 } else { 80 })
    }
}

Write-Host "Logs: $logs"
$check = Join-Path $PSScriptRoot "check.ps1"
Wait-Checks @(
    (Start-Check "Backend checks" "scripts" "powershell -NoProfile -ExecutionPolicy Bypass -File `"$check`"")
    (Start-Check "Frontend checks" "frontend" "npm run check")
)
# Every group ends with the log scan (G27), which reads the logs of the servers its group started.
$scan = "phase3\test_zz_g27_logs.py"
Wait-Checks @(
    (Start-Check "Black-box SQL (G18-G22)" "verification" "`"$python`" -m pytest -q phase3\test_g18_g22_sql.py $scan")
    (Start-Check "Black-box prompt (G23-G27)" "verification" "`"$python`" -m pytest -q phase3\test_harness.py phase3\test_g23_g26_prompt.py $scan")
    (Start-Check "Black-box chat (G28-G32)" "verification" "`"$python`" -m pytest -q phase3\test_g28_g32_chat.py $scan")
    (Start-Check "Evaluation checks" "evaluation" "`"$python`" -m pytest -q test_evaluation.py")
)
Wait-Checks @(Start-Check "Black-box API (G1-G16)" "verification" "`"$python`" -m pytest -q -s test_api.py")
Wait-Checks @(Start-Check "Browser tests" "frontend" "npm run e2e")

Write-Host ""
$results.GetEnumerator() | ForEach-Object {
    Write-Host ("{0,-28} {1}" -f $_.Key, $(if ($_.Value) { "PASS" } else { "FAIL" }))
}
if ($results.Values -contains $false) { Write-Host "GATE FAILED"; exit 1 }
Write-Host "GATE PASSED"
exit 0
