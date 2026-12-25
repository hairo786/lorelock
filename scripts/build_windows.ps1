<#
.SYNOPSIS
Builds LoreLockStudio.exe via PyInstaller and packages a clean portable Windows ZIP.
#>

param(
    [string]$Version = "1.6.0",
    [string]$PythonExe = "",
    [switch]$SkipZip,
    [switch]$ZipOnly
)

$ErrorActionPreference = "Stop"

if ($SkipZip -and $ZipOnly) {
    throw "Cannot specify both -SkipZip and -ZipOnly."
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ScriptDir
Set-Location $RepoRoot

$DistBundle = Join-Path $RepoRoot "dist\LoreLockStudio"

if (-not $ZipOnly) {
    if ($PythonExe -and (Test-Path $PythonExe)) {
        $ResolvedPython = $PythonExe
    } elseif (Test-Path (Join-Path $RepoRoot ".venv\Scripts\python.exe")) {
        $ResolvedPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    } else {
        $SysPy = Get-Command python -ErrorAction SilentlyContinue
        if (-not $SysPy) {
            throw "Python executable not found (checked -PythonExe, .venv\Scripts\python.exe, and PATH)."
        }
        $ResolvedPython = $SysPy.Source
    }

    Write-Host "Building LoreLockStudio.exe with PyInstaller ($ResolvedPython)..." -ForegroundColor Cyan
    & $ResolvedPython -m PyInstaller --noconfirm --clean (Join-Path $RepoRoot "lorelock.spec")
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed with exit code $LASTEXITCODE"
    }

    if (-not (Test-Path (Join-Path $DistBundle "LoreLockStudio.exe"))) {
        throw "Expected output missing: $DistBundle\LoreLockStudio.exe"
    }

    # Copy 1-click installer helpers, license, & third-party notices into the distributable folder
    Copy-Item (Join-Path $RepoRoot "scripts\Install-LoreLock.ps1") (Join-Path $DistBundle "Install-LoreLock.ps1") -Force
    Copy-Item (Join-Path $RepoRoot "scripts\Install-LoreLock.bat") (Join-Path $DistBundle "Install-LoreLock.bat") -Force
    if (Test-Path (Join-Path $RepoRoot "THIRD_PARTY_NOTICES.txt")) {
        Copy-Item (Join-Path $RepoRoot "THIRD_PARTY_NOTICES.txt") (Join-Path $DistBundle "THIRD_PARTY_NOTICES.txt") -Force
    }
    if (Test-Path (Join-Path $RepoRoot "LICENSE")) {
        Copy-Item (Join-Path $RepoRoot "LICENSE") (Join-Path $DistBundle "LICENSE") -Force
    }
    if (Test-Path (Join-Path $RepoRoot "COMMERCIAL_LICENSE.md")) {
        Copy-Item (Join-Path $RepoRoot "COMMERCIAL_LICENSE.md") (Join-Path $DistBundle "COMMERCIAL_LICENSE.md") -Force
    }
} elseif (-not (Test-Path (Join-Path $DistBundle "LoreLockStudio.exe"))) {
    throw "Cannot run -ZipOnly: expected bundle missing at $DistBundle\LoreLockStudio.exe"
}

# Guard: verify NO private workspace files or secrets leaked into dist\LoreLockStudio
$ForbiddenRelative = @(
    ".env",
    "catalog.json",
    "work",
    "raw",
    "library",
    "tools",
    "_secrets.vault.json",
    "_internal\.env",
    "_internal\catalog.json",
    "_internal\work",
    "_internal\raw",
    "_internal\library",
    "_internal\tools",
    "_internal\_secrets.vault.json"
)
foreach ($rel in $ForbiddenRelative) {
    $probe = Join-Path $DistBundle $rel
    if (Test-Path $probe) {
        throw "Privacy check failed! Forbidden personal file/folder found in build output: $probe"
    }
}

$InternalSrcDir = Join-Path $DistBundle "_internal\src"
if (Test-Path $InternalSrcDir) {
    $StaleBytecode = Get-ChildItem -Path $InternalSrcDir -Recurse -Force -ErrorAction SilentlyContinue | Where-Object {
        $_.Name -eq "__pycache__" -or $_.Extension -eq ".pyc"
    }
    if ($StaleBytecode) {
        throw "Clean build check failed! Bytecode cache found in bundled source tree: $($StaleBytecode[0].FullName)"
    }
}

if ($SkipZip) {
    Write-Host ""
    Write-Host "Build complete (ZIP skipped via -SkipZip)!" -ForegroundColor Green
    Write-Host "  Bundle folder : $DistBundle"
    exit 0
}

$ZipName = "LoreLockStudio-v$Version-Windows.zip"
$ZipPath = Join-Path $RepoRoot "dist\$ZipName"
$ShaPath = Join-Path $RepoRoot "dist\$ZipName.sha256"
if (Test-Path $ZipPath) {
    Remove-Item $ZipPath -Force
}
if (Test-Path $ShaPath) {
    Remove-Item $ShaPath -Force
}

Write-Host "Creating portable ZIP archive at $ZipPath ..." -ForegroundColor Cyan
$ProgressPreference = "SilentlyContinue"
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory(
    $DistBundle,
    $ZipPath,
    [System.IO.Compression.CompressionLevel]::Optimal,
    $true
)

$HashHex = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
[System.IO.File]::WriteAllText($ShaPath, "$HashHex  $ZipName`n", [System.Text.UTF8Encoding]::new($false))

Write-Host ""
Write-Host "Build & packaging complete!" -ForegroundColor Green
Write-Host "  Bundle folder : $DistBundle"
Write-Host "  Portable ZIP  : $ZipPath"
Write-Host "  SHA-256 file  : $ShaPath ($HashHex)"
