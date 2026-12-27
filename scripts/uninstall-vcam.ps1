<#
  Removes the virtual camera again. Run in PowerShell:
      powershell -NoProfile -ExecutionPolicy Bypass -File scripts\uninstall-vcam.ps1
#>

$ErrorActionPreference = "Continue"
$dest = Join-Path $env:LOCALAPPDATA "Jarvis\vcam"
$dll = Get-ChildItem -Path $dest -Recurse -Filter "UnityCaptureFilter64.dll" -ErrorAction SilentlyContinue | Select-Object -First 1

if ($dll) {
    $isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) {
        Start-Process -Verb RunAs -Wait -FilePath "regsvr32.exe" -ArgumentList "/u", "/s", "`"$($dll.FullName)`""
    } else {
        & regsvr32.exe /u /s "$($dll.FullName)"
    }
    Write-Host "Unregistered. Close Teams before deleting the folder."
} else {
    Write-Host "No UnityCapture install found under $dest"
}

Start-Sleep -Seconds 1
Remove-Item -Recurse -Force $dest -ErrorAction SilentlyContinue
Write-Host "Removed $dest" -ForegroundColor Green
