. (Join-Path $PSScriptRoot 'tunnel-common.ps1')
& (Join-Path $TaskRuntime 'venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'tunnel_runtime.py') stop
if ($LASTEXITCODE -ne 0) { throw 'Tunnel stop failed; inspect private runtime status' }
