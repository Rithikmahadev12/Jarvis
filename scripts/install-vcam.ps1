<#
  Installs UnityCapture, the virtual camera Teams picks up. Run once, in PowerShell:
      powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install-vcam.ps1

  It downloads the official MIT-licensed release from GitHub, unpacks it to %LOCALAPPDATA%\Jarvis\vcam,
  and registers the 64-bit filter. Windows asks for admin once, on the regsvr32 line. Nothing else on the
  machine is touched. Uninstall with scripts\uninstall-vcam.ps1.
#>

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dest = Join-Path $env:LOCALAPPDATA "Jarvis\vcam"
$zip = Join-Path $env:TEMP "unitycapture.zip"
$url = "https://github.com/schellingb/UnityCapture/archive/refs/heads/master.zip"

Write-Host "Jarvis camera effects need a virtual camera so Teams can see the effect."
Write-Host "Downloading UnityCapture (about 1 MB)..."
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
Expand-Archive -LiteralPath $zip -DestinationPath $dest -Force
Remove-Item $zip -Force

$dll = Get-ChildItem -Path $dest -Recurse -Filter "UnityCaptureFilter64.dll" | Select-Object -First 1
if (-not $dll) { throw "the download did not contain UnityCaptureFilter64.dll" }

$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host "Asking Windows for admin to register the camera..."
    Start-Process -Verb RunAs -Wait -FilePath "regsvr32.exe" -ArgumentList "/s", "`"$($dll.FullName)`""
} else {
    & regsvr32.exe /s "$($dll.FullName)"
}

$check = Get-ItemProperty -Path "HKCR:\CLSID\{AEAE1A44-2B4B-4C1C-AF5A-8AAE1B2A1234}\InprocServer32" -ErrorAction SilentlyContinue
if ($check) {
    Write-Host "Done. In Teams: Settings > Devices > Camera > Unity Video Capture." -ForegroundColor Green
    Write-Host "Then tell Jarvis: hey jarvis, start camera effects"
} else {
    Write-Host "Registered, but the CLSID is not in the registry. Reboot, then check Teams > Settings > Devices." -ForegroundColor Yellow
}
