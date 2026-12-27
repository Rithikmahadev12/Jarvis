<#
  Installs UnityCapture, the virtual camera Teams picks up. Run once, in PowerShell:
      powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install-vcam.ps1

  It downloads the official MIT-licensed release from GitHub, unpacks it to %LOCALAPPDATA%\Jarvis\vcam,
  and registers the filter (64-bit, plus 32-bit when present). Windows asks for admin once. Nothing else
  on the machine is touched. Uninstall with scripts\uninstall-vcam.ps1.
#>

$ErrorActionPreference = "Stop"
$dest = Join-Path $env:LOCALAPPDATA "Jarvis\vcam"
$zip = Join-Path $env:TEMP "unitycapture.zip"
$url = "https://github.com/schellingb/UnityCapture/archive/refs/heads/master.zip"

Write-Host "Jarvis camera effects need a virtual camera so Teams can see the effect."
Write-Host "Downloading UnityCapture (about 1 MB)..."
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
Expand-Archive -LiteralPath $zip -DestinationPath $dest -Force
Remove-Item $zip -Force

$dll64 = Get-ChildItem -Path $dest -Recurse -Filter "UnityCaptureFilter64.dll" | Select-Object -First 1
$dll32 = Get-ChildItem -Path $dest -Recurse -Filter "UnityCaptureFilter32.dll" | Select-Object -First 1
if (-not $dll64) { throw "the download did not contain UnityCaptureFilter64.dll" }

# One helper runs both regsvr32 lines, so Windows asks for admin only once.
$bat = Join-Path $env:TEMP "jarvis-vcam-register.cmd"
$lines = @("@echo off", "regsvr32.exe /s `"$($dll64.FullName)`"")
if ($dll32) { $lines += "regsvr32.exe /s `"$($dll32.FullName)`"" }
Set-Content -LiteralPath $bat -Value $lines -Encoding ASCII

$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) { & cmd.exe /c $bat }
else {
    Write-Host "Asking Windows for admin to register the camera..."
    Start-Process -Verb RunAs -Wait -FilePath "cmd.exe" -ArgumentList "/c", "`"$bat`"" -WindowStyle Hidden
}
Remove-Item -LiteralPath $bat -Force -ErrorAction SilentlyContinue

# UnityCapture's first device is 5C2CD55C-92AD-4999-8666-912BD3E70010 (64-bit).
# regsvr32 writes its InprocServer32 key; the camera-list entry sits in the video input category.
$clsid = "{5C2CD55C-92AD-4999-8666-912BD3E70010}"
$server = Get-ItemProperty -Path "HKLM:\SOFTWARE\Classes\CLSID\$clsid\InprocServer32" -ErrorAction SilentlyContinue
$device = Get-ItemProperty -Path "HKLM:\SOFTWARE\Classes\CLSID\{860BB310-5D01-11d0-BD3B-00A0C911CE86}\Instance\$clsid" -ErrorAction SilentlyContinue
if ($server) {
    Write-Host "Done. In Teams: Settings > Devices > Camera > Unity Video Capture." -ForegroundColor Green
    if (-not $device) { Write-Host "The camera-list entry is missing; if Teams does not list it, reboot once." -ForegroundColor Yellow }
    Write-Host "Quit Teams completely (tray icon > Quit) and open it again so it rescans cameras."
    Write-Host "Then tell Jarvis: hey jarvis, start camera effects"
} else {
    Write-Host "Not registered. Open an Administrator PowerShell and run:" -ForegroundColor Yellow
    Write-Host "  regsvr32 `"$($dll64.FullName)`""
    Write-Host "then reboot and check Teams > Settings > Devices."
}
