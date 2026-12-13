$TaskRoot = Split-Path -Parent $PSScriptRoot
& (Join-Path $TaskRoot '.runtime\venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'runtime.py') status
exit $LASTEXITCODE
