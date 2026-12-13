param([Parameter(Mandatory=$true)][string]$TunnelId)
$ErrorActionPreference = 'Stop'
$TaskRoot = Split-Path -Parent $PSScriptRoot
if ($TunnelId -notmatch '^tunnel_[A-Za-z0-9]{32}$') { throw 'A dedicated Secure MCP Tunnel ID is required' }
$TaskRuntime = Join-Path $TaskRoot '.runtime'
& (Join-Path $TaskRuntime 'venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'runtime.py') tokens | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not protect the private runtime directory' }
$TaskIdentityFile = Join-Path $TaskRuntime 'tunnel-identity'
if (Test-Path -LiteralPath $TaskIdentityFile) {
    if ([IO.File]::ReadAllText($TaskIdentityFile).Trim() -ne $TunnelId) { throw 'An identity already exists; preserve it and inspect before changing connections' }
} else { [IO.File]::WriteAllText($TaskIdentityFile, $TunnelId, [Text.UTF8Encoding]::new($false)) }
Write-Output '{"dedicated_tunnel_configured":true}'
