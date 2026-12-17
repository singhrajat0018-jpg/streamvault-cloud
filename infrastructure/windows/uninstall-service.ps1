<#
.SYNOPSIS
  Uninstalls the StreamVault Windows Service (Phase 3).
  Default: stops + deletes the service and PRESERVES all user data
  (database, media, secrets, logs under -DataRoot).
  Data deletion requires BOTH -RemoveData AND -ConfirmDataRemoval.
#>
[CmdletBinding()]
param(
  [string]$DataRoot = "C:\ProgramData\StreamVault",
  [switch]$RemoveData,
  [switch]$ConfirmDataRemoval
)
$ErrorActionPreference = "Stop"
$ServiceName = "StreamVault"

function Assert-Admin {
  $id = [Security.Principal.WindowsIdentity]::GetCurrent()
  $p = New-Object Security.Principal.WindowsPrincipal($id)
  if (-not $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "uninstall-service.ps1 must run elevated (Administrator)."
  }
}
Assert-Admin

$existing = sc.exe query $ServiceName 2>$null
if ($LASTEXITCODE -eq 0) {
  sc.exe stop $ServiceName | Out-Null
  Start-Sleep -Seconds 3
  sc.exe delete $ServiceName
  if ($LASTEXITCODE -ne 0) { throw "sc delete failed" }
  Write-Host "[uninstall] service deleted"
} else {
  Write-Host "[uninstall] service not present (nothing to delete)"
}

if ($RemoveData) {
  if (-not $ConfirmDataRemoval) {
    throw "-RemoveData requires -ConfirmDataRemoval: refusing to delete user data without explicit confirmation."
  }
  if (Test-Path $DataRoot) {
    Remove-Item -Recurse -Force $DataRoot
    Write-Host "[uninstall] data root removed: $DataRoot"
  }
} else {
  Write-Host "[uninstall] data preserved at $DataRoot (database, media, secrets, logs)"
}
Write-Host "[uninstall] done"
