<#
.SYNOPSIS
    Launcher for LoreLock Studio.
.DESCRIPTION
    Starts LoreLock Studio in your browser when run with no arguments,
    launches standalone Desktop App mode with -App, binds to LAN + OPDS with -Lan,
    enforces multi-user RBAC auth with -RequireAuth,
    or forwards CLI commands directly to `python -m src.cli`.
#>

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
$pythonExe = if (Test-Path $venvPython) { $venvPython } else { "python" }

Push-Location $repoRoot
try {
    if ($args.Count -eq 0) {
        & $pythonExe -m src.cli serve --open
    } else {
        $hasApp = $false
        $hasLan = $false
        $hasRequireAuth = $false
        $hasTls = $false
        $remaining = @()
        foreach ($arg in $args) {
            if ($arg -ieq "-App") {
                $hasApp = $true
            } elseif ($arg -ieq "-Lan") {
                $hasLan = $true
            } elseif ($arg -ieq "-RequireAuth") {
                $hasRequireAuth = $true
            } elseif ($arg -ieq "-Tls") {
                $hasTls = $true
            } else {
                $remaining += $arg
            }
        }

        if ($hasApp -or $hasLan -or $hasRequireAuth -or $hasTls) {
            if ($remaining.Count -gt 0 -and $remaining[0] -ieq "serve") {
                $remaining = if ($remaining.Count -gt 1) { $remaining[1..($remaining.Count - 1)] } else { @() }
            }
            $cliArgs = @("serve")
            if ($hasApp) { $cliArgs += "--app" }
            if ($hasLan) { $cliArgs += "--lan" }
            if ($hasRequireAuth) { $cliArgs += "--require-auth" }
            if ($hasTls) { $cliArgs += "--tls" }
            if ($remaining.Count -gt 0) {
                $cliArgs += $remaining
            }
            & $pythonExe -m src.cli @cliArgs
        } else {
            & $pythonExe -m src.cli @args
        }
    }
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
