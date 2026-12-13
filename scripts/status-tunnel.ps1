. (Join-Path $PSScriptRoot 'tunnel-common.ps1')
& (Join-Path $TaskRuntime 'venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'tunnel_runtime.py') status
if ($LASTEXITCODE -ne 0) { throw 'Tunnel status failed; inspect private runtime status' }
