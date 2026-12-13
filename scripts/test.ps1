$TaskRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $TaskRoot 'src'
& (Join-Path $TaskRoot '.runtime\venv\Scripts\python.exe') -m pytest (Join-Path $TaskRoot 'tests') -q
exit $LASTEXITCODE
