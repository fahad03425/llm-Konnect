<#
.SYNOPSIS
    Builds the native LLM-Konnect Desktop application (production React/TypeScript frontend + native Rust/Tauri executable + optional standalone installer).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\package_desktop.ps1
    powershell -ExecutionPolicy Bypass -File .\scripts\package_desktop.ps1 -BuildInstaller
#>
param(
    [switch]$BuildInstaller,
    [switch]$WithPyInstallerSidecar
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$desktopDir = Join-Path $root 'desktop'
$tauriDir = Join-Path $desktopDir 'src-tauri'
$venvPython = Join-Path $root 'backend\venv\Scripts\python.exe'

if ($WithPyInstallerSidecar) {
    Write-Host '=== Step 2A: Compiling Standalone Backend Sidecar (PyInstaller) ===' -ForegroundColor Cyan
    if (-not (Test-Path -LiteralPath $venvPython)) {
        throw "Backend venv not found at $venvPython"
    }
    & $venvPython -m pip install pyinstaller --quiet
    $binDir = Join-Path $tauriDir 'binaries'
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    $entryScript = Join-Path $root 'backend\run_sidecar.py'
    if (-not (Test-Path -LiteralPath $entryScript)) {
        @"
import argparse
import uvicorn
from app.main import app

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8760)
    args = p.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)
"@ | Set-Content -Path $entryScript -Encoding UTF8
    }
    Push-Location (Join-Path $root 'backend')
    try {
        & $venvPython -m PyInstaller --noconfirm --onefile --name konnect-backend --distpath $binDir $entryScript
        if ($LASTEXITCODE -ne 0) { throw 'PyInstaller sidecar compilation failed.' }
    } finally {
        Pop-Location
    }
}

$buildMode = if ($BuildInstaller) { 'Native Tauri installer (.msi / .exe)' } else { 'Native release app (no installer)' }
Write-Host "=== Building $buildMode with the production frontend ===" -ForegroundColor Cyan
Push-Location $desktopDir
try {
    if ($BuildInstaller) {
        npx tauri build
    } else {
        # Tauri CLI selects the production asset protocol and invokes
        # beforeBuildCommand. Raw `cargo build --release` had left the app
        # pointed at devUrl (localhost:5173), which fails after Vite stops.
        npx tauri build --no-bundle
    }
    if ($LASTEXITCODE -ne 0) { throw 'Tauri production build failed.' }
} finally {
    Pop-Location
}

$exePath = Join-Path $tauriDir 'target\release\app.exe'
if (-not (Test-Path -LiteralPath $exePath)) {
    throw "Tauri build completed without producing the expected app: $exePath"
}
Write-Host "Native desktop binary ready at: $exePath" -ForegroundColor Green
