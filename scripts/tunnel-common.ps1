$ErrorActionPreference = "Stop"
$TaskRoot = Split-Path -Parent $PSScriptRoot
$TaskRuntime = Join-Path $TaskRoot ".runtime"
$TaskTunnelExe = Join-Path $TaskRuntime "tools\tunnel-client.exe"
$TaskProfileDir = Join-Path $TaskRuntime "tunnel-client-profiles"
$TaskProfileName = "balatro"
$TaskProfileFile = Join-Path $TaskProfileDir "$TaskProfileName.yaml"
$TaskTunnelPidFile = Join-Path $TaskRuntime "tunnel-client.pid"
$TaskHealthFile = Join-Path $TaskRuntime "tunnel-health.url"
function Get-TaskTunnelPid {
  if (-not (Test-Path -LiteralPath $TaskTunnelPidFile)) { return 0 }
  $TaskPid = 0
  if (-not [int]::TryParse(([IO.File]::ReadAllText($TaskTunnelPidFile)).Trim(), [ref]$TaskPid) -or $TaskPid -le 0) { return 0 }
  $TaskProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $TaskPid" -ErrorAction SilentlyContinue
  if (-not $TaskProcess -or -not $TaskProcess.ExecutablePath -or -not $TaskProcess.CommandLine) { return 0 }
  if (-not ([IO.Path]::GetFullPath($TaskProcess.ExecutablePath)).Equals([IO.Path]::GetFullPath($TaskTunnelExe), [StringComparison]::OrdinalIgnoreCase)) { return 0 }
  if ($TaskProcess.CommandLine.IndexOf($TaskProfileDir, [StringComparison]::OrdinalIgnoreCase) -lt 0) { return 0 }
  return $TaskPid
}
function Test-TaskTunnelReady {
  if (-not (Test-Path -LiteralPath $TaskHealthFile)) { return $false }
  try {
    $TaskUrl = ([IO.File]::ReadAllText($TaskHealthFile)).Trim().TrimEnd('/')
    $TaskParsed = [uri]$TaskUrl
    if ($TaskParsed.Scheme -ne 'http' -or $TaskParsed.Host -ne '127.0.0.1') { return $false }
    $TaskResponse = Invoke-RestMethod -Uri "$TaskUrl/readyz" -TimeoutSec 3
    if ($TaskResponse -is [string]) { return $TaskResponse.Trim().ToLowerInvariant() -eq 'ready' }
    return $TaskResponse.ready -eq $true -or $TaskResponse.ok -eq $true
  } catch { return $false }
}
