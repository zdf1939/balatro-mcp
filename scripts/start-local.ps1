param([switch]$LaunchGame)
$ErrorActionPreference = 'Stop'
$TaskRoot = Split-Path -Parent $PSScriptRoot
$TaskPython = Join-Path $TaskRoot '.runtime\venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $TaskPython)) { throw 'Run scripts/install-local.ps1 first' }
$TaskArgs = @((Join-Path $PSScriptRoot 'runtime.py'),'start')
if ($LaunchGame) { $TaskArgs += '--launch-game' }
& $TaskPython @TaskArgs
if ($LASTEXITCODE -ne 0) { throw 'Balatro MCP start failed; inspect private runtime logs' }
