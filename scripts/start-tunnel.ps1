param([string]$HttpProxy = '', [switch]$LaunchGame)
. (Join-Path $PSScriptRoot 'tunnel-common.ps1')
if (-not (Test-Path -LiteralPath $TaskTunnelExe)) { throw 'Run scripts/install-tunnel.ps1 first' }
$TaskIdentity = Join-Path $TaskRuntime 'tunnel-identity'
if (-not (Test-Path -LiteralPath $TaskIdentity)) { throw 'Configure a dedicated Balatro Tunnel ID first; no other connector identity will be reused' }
$TaskId = [IO.File]::ReadAllText($TaskIdentity).Trim()
if ($TaskId -notmatch '^tunnel_[A-Za-z0-9]{32}$') { throw 'Dedicated tunnel identity is invalid' }
$TaskKey = $env:CONTROL_PLANE_API_KEY
if (-not $TaskKey) { $TaskKey = [Environment]::GetEnvironmentVariable('CONTROL_PLANE_API_KEY','User') }
if (-not $TaskKey) { throw 'The control-plane runtime credential is unavailable' }
& (Join-Path $PSScriptRoot 'start-local.ps1') | Out-Null
$TaskToken = [IO.File]::ReadAllText((Join-Path $TaskRuntime 'mcp-token')).Trim()
$TaskHeader = Join-Path $TaskRuntime 'local-auth.header'
$TaskExpectedHeader = 'Bearer ' + $TaskToken
if (-not (Test-Path -LiteralPath $TaskHeader) -or [IO.File]::ReadAllText($TaskHeader) -ne $TaskExpectedHeader) {
    [IO.File]::WriteAllText("$TaskHeader.tmp", $TaskExpectedHeader, [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath "$TaskHeader.tmp" -Destination $TaskHeader -Force
}
if (Test-Path -LiteralPath $TaskProfileFile) {
    $TaskYaml = [IO.File]::ReadAllText($TaskProfileFile)
    if (-not $TaskYaml.Contains($TaskId) -or -not $TaskYaml.Contains('http://127.0.0.1:18082/mcp')) { throw 'Existing dedicated tunnel profile differs; preserving it for inspection' }
} else {
    New-Item -ItemType Directory -Force -Path $TaskProfileDir | Out-Null
    $TaskPlaceholder = ('tunnel_' + ('0' * 32))
    & $TaskTunnelExe init --profile $TaskProfileName --profile-dir $TaskProfileDir --sample sample_mcp_remote_no_auth --tunnel-id $TaskPlaceholder --mcp-server-url 'http://127.0.0.1:18082/mcp' --health-listen-addr '127.0.0.1:0' --force > (Join-Path $TaskRuntime 'tunnel-init.log') 2>&1
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the dedicated tunnel profile' }
    $TaskYaml = [IO.File]::ReadAllText($TaskProfileFile)
    if (-not $TaskYaml.Contains($TaskPlaceholder)) { throw 'Unexpected tunnel profile identity field' }
    [IO.File]::WriteAllText($TaskProfileFile, $TaskYaml.Replace($TaskPlaceholder,$TaskId), [Text.UTF8Encoding]::new($false))
}
if (-not $HttpProxy) { $HttpProxy = $env:HTTPS_PROXY }
if (-not $HttpProxy) {
    $TaskProxySettings = Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' -ErrorAction SilentlyContinue
    if ($TaskProxySettings.ProxyEnable -eq 1) {
        $HttpProxy = [string]$TaskProxySettings.ProxyServer
        if ($HttpProxy -match '=') { foreach ($TaskPart in $HttpProxy -split ';') { if ($TaskPart -match '^(https|http)=(.+)$') { $HttpProxy=$matches[2]; break } } }
        if ($HttpProxy -notmatch '^https?://') { $HttpProxy='http://' + $HttpProxy }
    }
}
if ($HttpProxy) {
    $TaskParsedProxy = [uri]$HttpProxy
    if ($TaskParsedProxy.Scheme -notin @('http','https') -or $TaskParsedProxy.UserInfo) { throw 'Unsupported control-plane proxy' }
}
$TaskOldKey = $env:CONTROL_PLANE_API_KEY
$TaskOldProxy = $env:BALATRO_TUNNEL_PROXY
try {
    $env:CONTROL_PLANE_API_KEY = $TaskKey
    $env:BALATRO_TUNNEL_PROXY = $HttpProxy
    & (Join-Path $TaskRuntime 'venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'tunnel_runtime.py') start
    if ($LASTEXITCODE -ne 0) { throw 'Tunnel not ready; inspect private recovery status' }
    if ($LaunchGame) { & (Join-Path $PSScriptRoot 'start-local.ps1') -LaunchGame }
} finally { $env:CONTROL_PLANE_API_KEY=$TaskOldKey; $env:BALATRO_TUNNEL_PROXY=$TaskOldProxy; $TaskKey=$null; $TaskId=$null; $TaskToken=$null }
