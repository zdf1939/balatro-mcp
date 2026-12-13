$ErrorActionPreference = "Stop"
$TaskRoot = Split-Path -Parent $PSScriptRoot
$TaskRuntime = Join-Path $TaskRoot ".runtime"
$TaskVersion = "0.0.10"
$TaskTools = Join-Path $TaskRuntime "tools"
$TaskExe = Join-Path $TaskTools "tunnel-client.exe"
New-Item -ItemType Directory -Force -Path $TaskTools | Out-Null
if (Test-Path -LiteralPath $TaskExe) {
  $TaskInstalled = & $TaskExe --version
  if ($TaskInstalled -match '^0\.0\.10(\+|\s|$)') { Write-Output 'Pinned tunnel-client already installed'; exit 0 }
  throw 'Existing tunnel-client version differs; preserving it for inspection'
}
$TaskDownload = Join-Path $TaskRuntime "downloads"
New-Item -ItemType Directory -Force -Path $TaskDownload | Out-Null
$TaskAsset = "tunnel-client-v$TaskVersion-windows-amd64.zip"
$TaskBase = "https://github.com/openai/tunnel-client/releases/download/v$TaskVersion"
$TaskZip = Join-Path $TaskDownload $TaskAsset
$TaskSums = Join-Path $TaskDownload "tunnel-SHA256SUMS.txt"
Invoke-WebRequest -Uri "$TaskBase/$TaskAsset" -OutFile $TaskZip -UseBasicParsing
Invoke-WebRequest -Uri "$TaskBase/SHA256SUMS.txt" -OutFile $TaskSums -UseBasicParsing
$TaskLine = Get-Content -LiteralPath $TaskSums | Where-Object { $_ -match "\s+$([regex]::Escape($TaskAsset))$" } | Select-Object -First 1
if (-not $TaskLine) { throw 'Official tunnel-client checksum is missing' }
$TaskHasher = [Security.Cryptography.SHA256]::Create()
$TaskStream = [IO.File]::OpenRead($TaskZip)
try { $TaskHash = ([BitConverter]::ToString($TaskHasher.ComputeHash($TaskStream))).Replace('-','') }
finally { $TaskStream.Dispose(); $TaskHasher.Dispose() }
if ($TaskHash -ne ($TaskLine -split '\s+')[0]) { throw 'Tunnel archive checksum mismatch' }
$TaskExtract = Join-Path $TaskRuntime ("tunnel-extract-" + [guid]::NewGuid().ToString('N'))
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory($TaskZip, $TaskExtract)
$TaskBinary = Get-ChildItem -LiteralPath $TaskExtract -Recurse -Filter tunnel-client.exe -File | Select-Object -First 1
if (-not $TaskBinary) { throw 'Verified archive has no tunnel-client executable' }
Copy-Item -LiteralPath $TaskBinary.FullName -Destination $TaskExe
Write-Output 'Pinned tunnel-client installed and checksum verified'
