<#
.SYNOPSIS
  Installs the StreamVault Windows Service (Phase 3).
  Native pywin32 service, virtual account NT SERVICE\StreamVault (never
  LocalSystem), delayed-auto start, SCM recovery actions, ProgramData ACLs,
  loopback-only API. Run elevated. Idempotent: an existing service is
  replaced (data/secrets/media are preserved).

  Order matters: the service is CREATED FIRST because the virtual account
  NT SERVICE\StreamVault only resolves once an SCM service references it;
  ACL grants to that account (bootstrap step) must run after sc create.

.PARAMETER DataRoot
  Persistent data root. Default C:\ProgramData\StreamVault.
.PARAMETER PythonExe
  pythonw-capable Python 3.11+ with backend deps + pywin32. Default: PATH python.
.PARAMETER BackendDir
  Repo backend directory (package root). Default: <repo>\backend relative to this script.
.PARAMETER ApiPort
  Loopback API port written to service.json. Default 8000.
.PARAMETER FfmpegPath / FfprobePath
  Absolute paths to installer-bundled (Phase 10) or operator FFmpeg/FFprobe.
.PARAMETER SpikeDevAcl
  DEV SPIKE ONLY: grants the virtual service account read/execute on the
  user-profile Python installation so the service can start from a dev
  layout. Production installs the runtime under Program Files (Phase 10)
  and must NOT use this switch.
#>
[CmdletBinding()]
param(
  [string]$DataRoot = "C:\ProgramData\StreamVault",
  [string]$PythonExe = "",
  [string]$BackendDir = "",
  [int]$ApiPort = 8000,
  [string]$FfmpegPath = "",
  [string]$FfprobePath = "",
  [switch]$SpikeDevAcl
)
$ErrorActionPreference = "Stop"
$ServiceName = "StreamVault"

function Assert-Admin {
  $id = [Security.Principal.WindowsIdentity]::GetCurrent()
  $p = New-Object Security.Principal.WindowsPrincipal($id)
  if (-not $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "install-service.ps1 must run elevated (Administrator)."
  }
}
Assert-Admin
if (-not $BackendDir) { $BackendDir = Join-Path $PSScriptRoot "..\..\backend" }
$BackendDir = (Resolve-Path $BackendDir).Path
if (-not $PythonExe) { $PythonExe = (Get-Command python -ErrorAction Stop).Source }
$PythonW = Join-Path (Split-Path $PythonExe) "pythonw.exe"
if (-not (Test-Path $PythonW)) { $PythonW = $PythonExe }
Write-Host "[install] backend=$BackendDir python=$PythonW data=$DataRoot port=$ApiPort"

# --- replace an existing service (preserve data) ---
$existing = sc.exe query $ServiceName 2>$null
if ($LASTEXITCODE -eq 0) {
  Write-Host "[install] existing service found; stopping + deleting (data preserved)"
  sc.exe stop $ServiceName | Out-Null
  Start-Sleep -Seconds 2
  sc.exe delete $ServiceName | Out-Null
  Start-Sleep -Seconds 2
}

# --- 1) create service FIRST (virtual account resolves only after this) ---
$binPath = "`"$PythonW`" -m app.service_main"
& sc.exe create $ServiceName binPath= $binPath start= delayed-auto DisplayName= "StreamVault Streaming Service"
if ($LASTEXITCODE -ne 0) { throw "sc create failed" }
& sc.exe config $ServiceName obj= "NT SERVICE\StreamVault"
& sc.exe description $ServiceName "STREAMVAULT local streaming service: owns FFmpeg workers, scheduler and loopback API. Desktop is control-only."
& sc.exe failure $ServiceName reset= 86400 actions= restart/60000/restart/120000/restart/300000

# --- service process environment (registry): PYTHONPATH + local-pc profile ---
$regPath = "HKLM:\SYSTEM\CurrentControlSet\Services\$ServiceName"
$envVars = @(
  "PYTHONPATH=$BackendDir",
  "STREAMVAULT_PROFILE=local-pc",
  "STREAMVAULT_DATA_ROOT=$DataRoot",
  "STREAMVAULT_EMBEDDED_WORKER=0",
  "STREAMVAULT_STORAGE_BACKEND=local"
)
if ($FfmpegPath) { $envVars += "STREAMVAULT_FFMPEG_BIN=$FfmpegPath" }
if ($FfprobePath) { $envVars += "STREAMVAULT_FFPROBE_BIN=$FfprobePath" }
New-ItemProperty -Path $regPath -Name Environment -Value $envVars -PropertyType MultiString -Force | Out-Null

# --- 2) bootstrap ProgramData: dirs, secrets, ACLs, service.json ---
$env:PYTHONPATH = $BackendDir
$bootArgs = @("-m", "app.bootstrap_local", "--data-root", $DataRoot, "--port", "$ApiPort")
if ($FfmpegPath) { $bootArgs += @("--ffmpeg", $FfmpegPath) }
if ($FfprobePath) { $bootArgs += @("--ffprobe", $FfprobePath) }
& $PythonExe @bootArgs
if ($LASTEXITCODE -ne 0) { throw "bootstrap failed" }

# --- DEV SPIKE ONLY: let the virtual account read a user-profile Python ---
if ($SpikeDevAcl) {
  $pyHome = Split-Path $PythonExe
  $chain = @()
  $cur = $pyHome
  while ($cur -and $cur.Length -gt 3) { $chain += $cur; $cur = Split-Path $cur }
  foreach ($d in $chain) {
    icacls.exe $d /grant "NT SERVICE\StreamVault:(OI)(CI)RX" /C | Out-Null
  }
  # NOTE: no /T recursion needed — (OI)(CI) inheritable ACEs propagate to
  # existing children (verified empirically). A /T rewrite of the whole
  # Python tree took >10 min in the first spike attempt and is unnecessary.
  icacls.exe $pyHome /grant "NT SERVICE\StreamVault:(OI)(CI)RX" /C | Out-Null
  Write-Host "[install] SPIKE: granted RX on Python home chain to NT SERVICE\StreamVault (dev only)"
}

# --- start + health verification (loopback) ---
& sc.exe start $ServiceName
if ($LASTEXITCODE -ne 0) { throw "sc start failed (check logs in $DataRoot\logs)" }
$ok = $false
for ($i = 0; $i -lt 40; $i++) {
  Start-Sleep -Seconds 1
  try {
    $h = Invoke-RestMethod -Uri "http://127.0.0.1:$ApiPort/health" -TimeoutSec 3
    if ($h.status -eq "ok") { $ok = $true; break }
  } catch { }
}
if (-not $ok) { throw "service did not become healthy on 127.0.0.1:$ApiPort (see $DataRoot\logs\service.log)" }
$state = (sc.exe query $ServiceName | Select-String "STATE").Line.Trim()
Write-Host "[install] SUCCESS $state health-ok on 127.0.0.1:$ApiPort"
