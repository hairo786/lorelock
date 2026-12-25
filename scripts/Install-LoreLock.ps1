<#
.SYNOPSIS
Installs the standalone LoreLock Studio app into %LOCALAPPDATA%\LoreLock\App
and initializes the user data directories in %LOCALAPPDATA%\LoreLock.
#>

[CmdletBinding()]
param(
    [string]$SourceDir = ""
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ScriptDir

if ([string]::IsNullOrWhiteSpace($SourceDir)) {
    if (Test-Path (Join-Path $ScriptDir "LoreLockStudio.exe")) {
        $SourceDir = $ScriptDir
    } elseif (Test-Path (Join-Path $RepoRoot "dist\LoreLockStudio\LoreLockStudio.exe")) {
        $SourceDir = Join-Path $RepoRoot "dist\LoreLockStudio"
    } else {
        throw "Could not find LoreLockStudio.exe in '$ScriptDir' or '$RepoRoot\dist\LoreLockStudio'."
    }
}

$SourceExe = Join-Path $SourceDir "LoreLockStudio.exe"
$SourceInternal = Join-Path $SourceDir "_internal"
if (-not (Test-Path $SourceExe)) {
    throw "Missing LoreLockStudio.exe at $SourceExe"
}
if (-not (Test-Path $SourceInternal)) {
    throw "Missing _internal folder at $SourceInternal"
}

$LocalAppData = if ($env:LOCALAPPDATA) {
    $env:LOCALAPPDATA
} else {
    [Environment]::GetFolderPath("LocalApplicationData")
}

$DataDir = Join-Path $LocalAppData "LoreLock"
$AppDir = Join-Path $DataDir "App"
$InstalledExe = Join-Path $AppDir "LoreLockStudio.exe"

# Stop any running LoreLockStudio instance before replacing files
Get-Process -Name "LoreLockStudio" -ErrorAction SilentlyContinue | ForEach-Object {
    try {
        $_.CloseMainWindow() | Out-Null
        Start-Sleep -Milliseconds 300
        if (-not $_.HasExited) {
            $_ | Stop-Process -Force
        }
    } catch {
        $_ | Stop-Process -Force -ErrorAction SilentlyContinue
    }
}
for ($waitAttempt = 0; $waitAttempt -lt 10; $waitAttempt++) {
    if (-not (Get-Process -Name "LoreLockStudio" -ErrorAction SilentlyContinue)) {
        break
    }
    Start-Sleep -Milliseconds 300
}
Start-Sleep -Milliseconds 800

# Create clean AppData folders
foreach ($dir in @(
    $DataDir,
    $AppDir,
    (Join-Path $DataDir "raw"),
    (Join-Path $DataDir "raw\_inbox"),
    (Join-Path $DataDir "work"),
    (Join-Path $DataDir "library")
)) {
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
}

# Initialize empty catalog.json if missing
$CatalogPath = Join-Path $DataDir "catalog.json"
if (-not (Test-Path $CatalogPath)) {
    [System.IO.File]::WriteAllText($CatalogPath, "[]`n", [System.Text.UTF8Encoding]::new($false))
}

# Seed starter calque dictionaries if missing in user AppData
foreach ($calqueName in @("calques.json", "calques_ja.json", "calques_ko.json")) {
    $DestCalque = Join-Path $DataDir $calqueName
    $SrcCalque = Join-Path $SourceInternal $calqueName
    if (-not (Test-Path $DestCalque) -and (Test-Path $SrcCalque)) {
        Copy-Item -Path $SrcCalque -Destination $DestCalque -Force
    }
}

# Replace App binaries cleanly
$DestInternal = Join-Path $AppDir "_internal"
if (Test-Path $DestInternal) {
    Remove-Item -Path $DestInternal -Recurse -Force
}
Copy-Item -Path $SourceExe -Destination $InstalledExe -Force
Copy-Item -Path $SourceInternal -Destination $DestInternal -Recurse -Force
foreach ($noticeFile in @("LICENSE", "COMMERCIAL_LICENSE.md", "THIRD_PARTY_NOTICES.txt")) {
    $SrcNotice = Join-Path $SourceDir $noticeFile
    if (Test-Path $SrcNotice) {
        Copy-Item -Path $SrcNotice -Destination (Join-Path $AppDir $noticeFile) -Force
    }
}

# Create Desktop and Start Menu shortcuts
$DesktopDir = [Environment]::GetFolderPath("Desktop")
$StartMenuDir = Join-Path ([Environment]::GetFolderPath("Programs")) ""
if (-not $StartMenuDir) {
    $StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
}

$Shell = New-Object -ComObject WScript.Shell
$CreatedShortcuts = @()
foreach ($lnkDir in @($DesktopDir, $StartMenuDir)) {
    if ([string]::IsNullOrWhiteSpace($lnkDir)) { continue }
    New-Item -ItemType Directory -Path $lnkDir -Force | Out-Null
    $LnkPath = Join-Path $lnkDir "LoreLock Studio.lnk"
    $sc = $Shell.CreateShortcut($LnkPath)
    $sc.TargetPath = $InstalledExe
    $sc.Arguments = ""
    $sc.WorkingDirectory = $AppDir
    $sc.Description = "LoreLock Studio Desktop App"
    $sc.IconLocation = "$InstalledExe,0"
    $sc.Save()
    $CreatedShortcuts += $LnkPath
}

Write-Host ""
Write-Host "LoreLock Studio installed successfully!" -ForegroundColor Green
Write-Host "  App executable : $InstalledExe"
Write-Host "  User data root : $DataDir"
foreach ($s in $CreatedShortcuts) {
    Write-Host "  Shortcut       : $s"
}
