param([string]$PythonExe = 'python', [switch]$InstallMod, [switch]$InstallGameDependencies, [string]$BalatroPath = '')
$ErrorActionPreference = 'Stop'
$TaskRoot = Split-Path -Parent $PSScriptRoot
$TaskRuntime = Join-Path $TaskRoot '.runtime'
$TaskBootstrap = Join-Path $TaskRuntime 'uv-bootstrap'
$TaskUv = Join-Path $TaskBootstrap 'Scripts\uv.exe'
New-Item -ItemType Directory -Force -Path $TaskRuntime | Out-Null
if (-not (Test-Path -LiteralPath $TaskUv)) {
    & $PythonExe -m venv $TaskBootstrap
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the component bootstrap environment' }
    & (Join-Path $TaskBootstrap 'Scripts\python.exe') -m pip install --disable-pip-version-check 'uv==0.12.1'
    if ($LASTEXITCODE -ne 0) { throw 'Could not install pinned uv' }
}
$env:UV_PROJECT_ENVIRONMENT = Join-Path $TaskRuntime 'venv'
$env:UV_CACHE_DIR = Join-Path $TaskRuntime 'uv-cache'
$env:UV_HTTP_TIMEOUT = '30'
if (-not $env:HTTPS_PROXY) {
    $TaskProxy = Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' -ErrorAction SilentlyContinue
    if ($TaskProxy.ProxyEnable -eq 1) {
        $TaskProxyAddress = [string]$TaskProxy.ProxyServer
        if ($TaskProxyAddress -match '=') { foreach ($TaskPart in $TaskProxyAddress -split ';') { if ($TaskPart -match '^(https|http)=(.+)$') { $TaskProxyAddress=$matches[2]; break } } }
        if ($TaskProxyAddress -notmatch '^https?://') { $TaskProxyAddress='http://' + $TaskProxyAddress }
        $env:HTTPS_PROXY=$TaskProxyAddress
    }
}
& $TaskUv sync --frozen --all-groups --no-install-project --project $TaskRoot --python $PythonExe
if ($LASTEXITCODE -ne 0) { throw 'Frozen runtime installation failed' }
$TaskPython = Join-Path $TaskRuntime 'venv\Scripts\python.exe'
& $TaskPython (Join-Path $PSScriptRoot 'runtime.py') tokens
if ($LASTEXITCODE -ne 0) { throw 'Private runtime configuration failed' }
if ($InstallMod) {
    $TaskArgs = @((Join-Path $PSScriptRoot 'runtime.py'),'install-mod')
    if ($BalatroPath) { $TaskArgs += @('--game-path', $BalatroPath) }
    if ($InstallGameDependencies) { $TaskArgs += '--dependencies' }
    & $TaskPython @TaskArgs
    if ($LASTEXITCODE -ne 0) { throw 'Reversible Mod installation failed' }
}
