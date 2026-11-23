<#
.SYNOPSIS
    Optional offline speech provisioning script for LLM-Konnect (Windows x64).
.DESCRIPTION
    Provisions pinned CPU-only whisper.cpp runtime (v1.9.2) and the selected multilingual
    Q5 model (base-q5_1 by default, or tiny-q5_1 as a low-resource option), plus optional
    eSpeak NG (1.52.0) for offline Urdu read-aloud.

    Supports both online download (with strict SHA-256 verification) and fully air-gapped
    installation from a pre-staged directory via -OfflineDir.
.EXAMPLE
    .\scripts\setup_speech.ps1
    Installs whisper.cpp v1.9.2 and ggml-base-q5_1.bin (~57 MB).
.EXAMPLE
    .\scripts\setup_speech.ps1 -Model tiny
    Installs whisper.cpp v1.9.2 and ggml-tiny-q5_1.bin (~31 MB) only.
.EXAMPLE
    .\scripts\setup_speech.ps1 -OfflineDir D:\staged-speech -Model base -IncludeEspeak
    Installs completely offline from pre-staged files with SHA-256 verification.
#>
param(
    [ValidateSet('large-v3-turbo', 'base', 'tiny', 'small', 'both')]
    [string]$Model = 'large-v3-turbo',
    [string]$OfflineDir = '',
    [switch]$IncludeEspeak,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$speechDir = Join-Path $root 'data\speech'
$binDir = Join-Path $speechDir 'bin'
$modelsDir = Join-Path $speechDir 'models'
$espeakDir = Join-Path $speechDir 'espeak-ng'
$stagingDir = Join-Path $speechDir '_staging'

$ARTIFACTS = @{
    whisper_zip = @{
        Name    = 'whisper-bin-x64-v1.9.2.zip'
        AltName = 'whisper-bin-x64.zip'
        Url     = 'https://github.com/ggml-org/whisper.cpp/releases/download/v1.9.2/whisper-bin-x64.zip'
        Sha256  = '49dcc16de826f20bd53d44f947a1ae49dfa81f86cad67a64d80820cb192d674a'
    }
    base = @{
        Name   = 'ggml-base-q5_1.bin'
        Url    = 'https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base-q5_1.bin'
        Sha256 = '422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898'
    }
    tiny = @{
        Name   = 'ggml-tiny-q5_1.bin'
        Url    = 'https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny-q5_1.bin'
        Sha256 = '818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7'
    }
    small = @{
        Name   = 'ggml-small-q5_1.bin'
        Url    = 'https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin'
        Sha256 = 'ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb'
    }
    'large-v3-turbo' = @{
        Name   = 'ggml-large-v3-turbo-q5_0.bin'
        Url    = 'https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin'
        Sha256 = '394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2'
    }
    espeak_msi = @{
        Name    = 'espeak-ng-1.52.0.msi'
        AltName = 'espeak-ng.msi'
        Url     = 'https://github.com/espeak-ng/espeak-ng/releases/download/1.52.0/espeak-ng.msi'
        Sha256  = '7f673c709ea5dd579d3b5ebb98688cc575328a6ab7438d2bc405b88cedaeafb9'
    }
}

function Assert-Sha256([string]$Path, [string]$Expected) {
    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $Expected.ToLower()) {
        throw "SHA-256 verification failed for $Path. Expected $Expected, got $actual."
    }
    Write-Host "  [OK] SHA-256 verified: $(Split-Path -Leaf $Path)" -ForegroundColor Green
}

function Acquire-Artifact([hashtable]$Spec, [string]$DestPath) {
    if ((Test-Path -LiteralPath $DestPath) -and (-not $Force)) {
        try {
            Assert-Sha256 $DestPath $Spec.Sha256
            return $DestPath
        } catch {
            Write-Host "  Existing file failed checksum; replacing..." -ForegroundColor Yellow
            Remove-Item -LiteralPath $DestPath -Force
        }
    }

    if ($OfflineDir) {
        $candidates = @((Join-Path $OfflineDir $Spec.Name))
        if ($Spec.AltName) { $candidates += (Join-Path $OfflineDir $Spec.AltName) }
        $src = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        if (-not $src) {
            throw "Offline artifact '$($Spec.Name)' not found in '$OfflineDir'. Stage the required files first."
        }
        Copy-Item -LiteralPath $src -Destination $DestPath -Force
        Assert-Sha256 $DestPath $Spec.Sha256
        return $DestPath
    }

    Write-Host "  Downloading $($Spec.Name)..." -ForegroundColor Cyan
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curl) {
        & $curl.Source -fL --retry 3 --retry-delay 2 -o $DestPath $Spec.Url
        if ($LASTEXITCODE -ne 0) { throw "Download failed for $($Spec.Url)" }
    } else {
        Invoke-WebRequest -Uri $Spec.Url -OutFile $DestPath -UseBasicParsing
    }
    Assert-Sha256 $DestPath $Spec.Sha256
    return $DestPath
}

New-Item -ItemType Directory -Force -Path $binDir, $modelsDir, $stagingDir | Out-Null

Write-Host "Provisioning LLM-Konnect offline speech assets into $speechDir" -ForegroundColor Cyan

# 1. whisper.cpp CPU runtime
$zipDest = Join-Path $stagingDir $ARTIFACTS.whisper_zip.Name
Acquire-Artifact $ARTIFACTS.whisper_zip $zipDest | Out-Null
$existingServer = Join-Path $binDir 'Release\whisper-server.exe'
$existingCli = Join-Path $binDir 'Release\whisper-cli.exe'
if ($Force -or -not ((Test-Path -LiteralPath $existingServer) -and (Test-Path -LiteralPath $existingCli))) {
    Write-Host "  Extracting whisper.cpp v1.9.2 CPU binaries..." -ForegroundColor Cyan
    Expand-Archive -LiteralPath $zipDest -DestinationPath $binDir -Force
} else {
    Write-Host "  [OK] whisper.cpp binaries already extracted (use -Force to overwrite)." -ForegroundColor Green
}

# 2. Selected multilingual Q5 model(s) — install only what the user selected
$modelsToInstall = if ($Model -eq 'both') { @('base', 'tiny') } else { @($Model) }
foreach ($m in $modelsToInstall) {
    $spec = $ARTIFACTS[$m]
    $modelDest = Join-Path $modelsDir $spec.Name
    Acquire-Artifact $spec $modelDest | Out-Null
}

# 3. Optional eSpeak NG for offline Urdu read-aloud
if ($IncludeEspeak) {
    $msiDest = Join-Path $stagingDir $ARTIFACTS.espeak_msi.Name
    Acquire-Artifact $ARTIFACTS.espeak_msi $msiDest | Out-Null
    $existingEspeak = Join-Path $espeakDir 'eSpeak NG\espeak-ng.exe'
    if ($Force -or -not (Test-Path -LiteralPath $existingEspeak)) {
        New-Item -ItemType Directory -Force -Path $espeakDir | Out-Null
        Write-Host "  Extracting eSpeak NG 1.52.0 locally (no admin privileges required)..." -ForegroundColor Cyan
        Start-Process -FilePath 'msiexec.exe' -ArgumentList @('/a', $msiDest, '/qn', "TARGETDIR=$espeakDir") -Wait -NoNewWindow
    } else {
        Write-Host "  [OK] eSpeak NG already extracted (use -Force to overwrite)." -ForegroundColor Green
    }
}

Write-Host ""
Write-Host "Offline speech provisioning complete." -ForegroundColor Green
Write-Host "  whisper.cpp runtime : $binDir"
Write-Host "  Speech models       : $modelsDir"
if ($IncludeEspeak) {
    Write-Host "  Optional Urdu TTS   : $espeakDir"
}
Write-Host "  English Read-Aloud  : Uses installed local Windows SAPI desktop voices (no extra download)."
