$TaskRoot = Split-Path -Parent $PSScriptRoot
if ((Test-Path -LiteralPath (Join-Path $TaskRoot '.runtime\tunnel-client.pid')) -or (Test-Path -LiteralPath (Join-Path $TaskRoot '.runtime\tunnel-supervisor.json'))) { & (Join-Path $PSScriptRoot 'stop-tunnel.ps1') }
& (Join-Path $TaskRoot '.runtime\venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'runtime.py') stop
exit $LASTEXITCODE
