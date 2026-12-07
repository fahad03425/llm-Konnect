param(
    [switch]$UseTauri
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$tauriBin = Join-Path $root 'desktop/src-tauri/target/release/app.exe'
if ($UseTauri -or (Test-Path -LiteralPath $tauriBin)) {
    if (Test-Path -LiteralPath $tauriBin) {
        Write-Host 'Launching native LLM-Konnect Tauri desktop application (auto-manages backend).' -ForegroundColor Cyan
        $env:LLM_KONNECT_ROOT = $root
        Start-Process -FilePath $tauriBin -WorkingDirectory $root
        exit 0
    } elseif ($UseTauri) {
        Write-Host 'Starting LLM-Konnect in Tauri dev shell (auto-manages backend).' -ForegroundColor Cyan
        $env:LLM_KONNECT_ROOT = $root
        Push-Location (Join-Path $root 'desktop')
        try { npm run tauri dev } finally { Pop-Location }
        exit 0
    }
}

$backendUrl = 'http://127.0.0.1:8760/api/health'
$frontendUrl = 'http://127.0.0.1:5173/'

function Test-BackendReady {
    try {
        $response = Invoke-WebRequest -Uri $backendUrl -TimeoutSec 1 -UseBasicParsing
        if ($response.StatusCode -ne 200) { return $false }
        $health = $response.Content | ConvertFrom-Json
        return $health.status -eq 'ok'
    } catch { return $false }
}

function Test-FrontendReady {
    try {
        $response = Invoke-WebRequest -Uri $frontendUrl -TimeoutSec 2 -UseBasicParsing
        return $response.StatusCode -eq 200
    } catch { return $false }
}

function Wait-ForService([scriptblock]$Probe, [int]$Seconds) {
    for ($i = 0; $i -lt $Seconds; $i++) {
        if (& $Probe) { return $true }
        Start-Sleep -Seconds 1
    }
    return (& $Probe)
}

Write-Host 'Starting LLM-Konnect desktop application.' -ForegroundColor Cyan

if (-not (Test-BackendReady)) {
    $backendListeners = @(Get-NetTCPConnection -State Listen -LocalPort 8760 -ErrorAction SilentlyContinue)
    if ($backendListeners.Count -gt 0) {
        Write-Host 'Port 8760 is occupied. Waiting for its API to become healthy.' -ForegroundColor Yellow
    } else {
        $globalPython = (Get-Command python -ErrorAction SilentlyContinue).Source
        $candidates = @(
            (Join-Path $root '.venv/Scripts/python.exe'),
            (Join-Path $root 'backend/venv/Scripts/python.exe'),
            (Join-Path $root '.test-python313/python.exe'),
            $globalPython
        ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
        $python = $null
        foreach ($candidate in $candidates) {
            & $candidate -c 'import fastapi, uvicorn' 2>$null
            if ($LASTEXITCODE -eq 0) { $python = $candidate; break }
        }
        if (-not $python) { throw 'No working Python with FastAPI and Uvicorn was found. Install backend/requirements.txt in a Python environment.' }
        $logDir = Join-Path $root 'data/logs'
        New-Item -ItemType Directory -Force -Path $logDir | Out-Null
        try {
            Start-Process -FilePath $python -ArgumentList @('-m','uvicorn','app.main:app','--port','8760','--host','127.0.0.1') -WorkingDirectory (Join-Path $root 'backend') -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logDir 'backend.log') -RedirectStandardError (Join-Path $logDir 'backend-error.log')
        } catch {
            throw "Could not start the backend API. See $logDir. $($_.Exception.Message)"
        }
    }
} else {
    Write-Host 'Backend is healthy on port 8760.' -ForegroundColor Green
}

if (-not (Wait-ForService { Test-BackendReady } 30)) {
    throw "Backend did not become healthy on port 8760. Check $root/data/logs/backend-error.log."
}

if (-not (Test-FrontendReady)) {
    $frontendListeners = @(Get-NetTCPConnection -State Listen -LocalPort 5173 -ErrorAction SilentlyContinue)
    if ($frontendListeners.Count -gt 0) {
        Write-Host 'Port 5173 is occupied. Waiting for the existing frontend.' -ForegroundColor Yellow
        if (-not (Wait-ForService { Test-FrontendReady } 20)) {
            throw 'Port 5173 has a listener, but it did not serve the desktop frontend. No duplicate frontend was started.'
        }
    } else {
        Write-Host 'Starting frontend on port 5173.' -ForegroundColor Yellow
        Start-Process -FilePath 'cmd.exe' -ArgumentList @('/c','npm run dev') -WorkingDirectory (Join-Path $root 'desktop') -WindowStyle Hidden
        if (-not (Wait-ForService { Test-FrontendReady } 30)) {
            throw 'Frontend did not become ready on port 5173. Check the npm/Vite startup output.'
        }
    }
} else {
    Write-Host 'Frontend is ready on port 5173.' -ForegroundColor Green
}

Start-Process 'msedge.exe' -ArgumentList '--app=http://127.0.0.1:5173/','--window-size=1280,820'
Write-Host 'LLM-Konnect desktop application is ready.' -ForegroundColor Green

