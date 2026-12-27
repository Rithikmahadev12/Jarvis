# install-camfx.ps1 - deps, own virtual-camera filter, asset warm-up, selftest.
# Run from C:\Users\Rithik\Jarvis :  powershell -ExecutionPolicy Bypass -File .\install-camfx.ps1
# No OBS needed: this registers UnityCapture, a single DirectShow filter it downloads once.

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
Write-Host "camfx install" -ForegroundColor Cyan

# 1. python
$py = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $py) { Write-Host "python is not on PATH. Install it, then run this again." -ForegroundColor Red; exit 1 }

# 2. packages
Write-Host "installing packages (numpy, pillow, opencv-python, pyvirtualcam, mediapipe)..."
python -m pip install --upgrade --quiet numpy pillow opencv-python pyvirtualcam mediapipe
if ($LASTEXITCODE -ne 0) { Write-Host "pip failed, see the lines above." -ForegroundColor Red; exit 1 }

# 3. the camera filter. UnityCapture, kept in LOCALAPPDATA so the registration stays valid.
$obs = Get-ChildItem "C:\Program Files\OBS Studio\data\obs-plugins\win-dshow" -Filter "*.dll" -ErrorAction SilentlyContinue
$ready = $false
if ($obs) {
    Write-Host "OBS virtual camera driver found (used as the backend)." -ForegroundColor Green
    $ready = $true
}
if (-not $ready) {
    $root = Join-Path $env:LOCALAPPDATA 'jarvis-cat\driver'
    $dll  = Join-Path $root 'UnityCaptureFilter64.dll'
    if (-not (Test-Path $dll)) {
        Write-Host "downloading the UnityCapture filter (1 MB, once)..."
        New-Item -ItemType Directory -Force -Path $root | Out-Null
        $zip = Join-Path $env:TEMP 'unitycapture.zip'
        Invoke-WebRequest -Uri 'https://codeload.github.com/schellingb/UnityCapture/zip/refs/heads/master' -OutFile $zip -UseBasicParsing
        Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $env:TEMP 'unitycapture') -Force
        $src = Get-ChildItem (Join-Path $env:TEMP 'unitycapture') -Recurse -Filter 'Install' -Directory | Select-Object -First 1
        if (-not $src) { Write-Host "UnityCapture zip had no Install folder." -ForegroundColor Red; exit 1 }
        Copy-Item (Join-Path $src.FullName '*') $root -Recurse -Force
    }
    Write-Host "registering the camera filter (a Windows admin prompt appears)..." -ForegroundColor Yellow
    Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', "`"$root\Install.bat`"" -WorkingDirectory $root -Verb RunAs -Wait
}

# 4. is there a device pyvirtualcam can open now?
python -c "from jarvis_cat import vcam; ok, why = vcam.probe(); print('  ' + why); raise SystemExit(0 if ok else 1)"
if ($LASTEXITCODE -ne 0) { Write-Host "camera filter not usable yet - log out and back in, then run this again." -ForegroundColor Red; exit 1 }

# 5. reference plates, fetched once (skipped cleanly when offline)
Write-Host "warming reference stills (drop your own helmet.png / gauntlet.png in %LOCALAPPDATA%\jarvis-cat\camfx to override)..."
python -c "from jarvis_cat import camfx_assets as a; r=a.warm(); print('  ' + ', '.join(f'{k} {\"ok\" if v else \"drawn fallback\"}' for k,v in r.items()))"

# 6. checks
Write-Host "compiling..."
python -m py_compile jarvis_cat\snap.py jarvis_cat\boxpen.py jarvis_cat\pose_track.py jarvis_cat\camfx.py jarvis_cat\camfx_triggers.py jarvis_cat\camfx_assets.py jarvis_cat\vcam.py jarvis_cat\camfx_wire.py
if ($LASTEXITCODE -ne 0) { Write-Host "compile failed." -ForegroundColor Red; exit 1 }

Write-Host "running the headless tests..."
python -m unittest jarvis_cat.tests.test_camfx -v
$code = $LASTEXITCODE

Write-Host ""
if ($code -eq 0) {
    Write-Host "camfx is installed and the tests pass." -ForegroundColor Green
    Write-Host "In Teams: Settings > Devices > Camera > 'Unity Video Capture'. One switch, then leave it."
    Write-Host "Nothing is added to the call until you arm something - pass-through is plain camera."
    Write-Host "Then say: hey jarvis, if i snap, put the iron man suit on me, just one snap."
} else {
    Write-Host "tests failed, see the output above." -ForegroundColor Red
}
exit $code
