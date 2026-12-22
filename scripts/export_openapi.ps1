Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location (Join-Path $root 'backend')
$python = 'python'
if (Test-Path '.venv\Scripts\python.exe') { $python = '.venv\Scripts\python.exe' }
$env:PYTHONPATH = (Get-Location).Path
& $python -c "import json, pathlib; from app.main import app; p=pathlib.Path('../docs/contract/openapi.json'); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + '\n', encoding='utf-8'); print('wrote', p)"
