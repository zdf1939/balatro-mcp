$ErrorActionPreference='Stop'
$TaskRoot=Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH=Join-Path $TaskRoot 'src'
& (Join-Path $TaskRoot '.runtime\venv\Scripts\python.exe') -m balatro_mcp.server --stdio
exit $LASTEXITCODE
