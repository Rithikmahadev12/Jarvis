<#
.SYNOPSIS
    Publishes JarvisPixel.exe from the vendored source.

.DESCRIPTION
    third_party/openpixel is a source export; Windows needs a compiled exe. Both
    CI and jarvis_cat/openpixel.py call this. Output is framework-carrying by
    default (self-contained), so a machine without the .NET 10 desktop runtime
    can still run it.

.PARAMETER Source
    Source tree. Defaults to third_party/openpixel in the repo root.

.PARAMETER OutputDir
    Where JarvisPixel.exe lands. Defaults to openpixel-out in the repo root.

.PARAMETER FrameworkDependent
    Publish without bundling the runtime. Smaller, needs .NET 10 installed.

.EXAMPLE
    pwsh -File tools/openpixel/build.ps1 -OutputDir openpixel-out
#>
param(
    [string]$Source = "third_party/openpixel",
    [string]$OutputDir = "openpixel-out",
    [switch]$FrameworkDependent
)

$ErrorActionPreference = "Stop"

$dotnet = (Get-Command dotnet -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $dotnet) {
    # winget and the SDK installer update the machine PATH, but a process that was
    # already running (the Jarvis exe, an old shell) keeps the PATH it started with.
    foreach ($p in @(
            (Join-Path $env:ProgramFiles "dotnet\dotnet.exe"),
            (Join-Path ${env:ProgramFiles(x86)} "dotnet\dotnet.exe"),
            (Join-Path $env:LOCALAPPDATA "Microsoft\dotnet\dotnet.exe"),
            (Join-Path $env:USERPROFILE ".dotnet\dotnet.exe"))) {
        if ($p -and (Test-Path $p)) { $dotnet = $p; break }
    }
}
if (-not $dotnet) {
    throw "dotnet is not on PATH. Install the .NET 10 SDK, then run this again."
}
$env:PATH = (Split-Path $dotnet) + ";" + $env:PATH

$src = Resolve-Path -Path $Source -ErrorAction SilentlyContinue
if (-not $src) { throw "no OpenPixel source at $Source" }
$csproj = Join-Path $src "OpenPixel.csproj"
if (-not (Test-Path $csproj)) { throw "$csproj is missing; the vendored tree looks incomplete" }

$out = [System.IO.Path]::GetFullPath((Join-Path (Get-Location) $OutputDir))
New-Item -ItemType Directory -Force -Path $out | Out-Null

$version = "unknown"
try { $version = (Get-Content (Join-Path $src "version.txt") -Raw).Trim() } catch { }
Write-Host "building OpenPixel $version from $src"

$selfContained = if ($FrameworkDependent) { "false" } else { "true" }

Push-Location $src
try {
    & $dotnet publish OpenPixel.csproj -c Release -r win-x64 --self-contained $selfContained `
        -o $out -p:PublishSingleFile=false -p:DebugType=none -p:SkipRootRefresh=true
    if ($LASTEXITCODE -ne 0) { throw "dotnet publish exited $LASTEXITCODE" }
}
finally {
    Pop-Location
}

$exe = Join-Path $out "JarvisPixel.exe"
if (-not (Test-Path $exe)) { throw "dotnet publish produced no JarvisPixel.exe in $out" }

Write-Host "built $exe"
