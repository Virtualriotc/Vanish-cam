#requires -Version 5.1
<#
.SYNOPSIS
  One-command Windows installer for VanishCam (100% local virtual camera vanish app).
.DESCRIPTION
  Installs uv if missing, syncs the Python environment, downloads & SHA-256 verifies
  MediaPipe models, creates Desktop & Start Menu shortcuts launching VanishCam without
  a console window, and checks for OBS Studio Virtual Camera.
#>
param(
    [switch]$NoLaunch,
    [switch]$WithVoiceAI
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

Write-Host "==> 1/4 Checking uv..." -ForegroundColor Cyan
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installing uv (Python package manager)..."
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $env:Path = "$env:USERPROFILE\.local\bin;$env:USERPROFILE\.cargo\bin;$env:Path"
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv was installed but is not on PATH yet. Close and reopen PowerShell, then re-run scripts\install_win.ps1."
}

Write-Host "==> 2/4 Syncing Python environment (uv sync)..." -ForegroundColor Cyan
& uv sync

if ($WithVoiceAI) {
    Write-Host "==> 3/4 Downloading & SHA-256 verifying vision + streaming AI voice models..." -ForegroundColor Cyan
    & uv run vanish-cam-setup --voice-models --speaker-encoder
} else {
    Write-Host "==> 3/4 Downloading & SHA-256 verifying vision models..." -ForegroundColor Cyan
    & uv run vanish-cam-setup
}

Write-Host "==> 4/4 Creating Desktop & Start Menu shortcuts..." -ForegroundColor Cyan
$PythonW = Join-Path $RepoRoot ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $PythonW)) {
    $PythonW = Join-Path $RepoRoot ".venv\Scripts\python.exe"
}
if (-not (Test-Path $PythonW)) {
    throw "Expected Python runtime at $PythonW after uv sync."
}

$WshShell = New-Object -ComObject WScript.Shell
$ShortcutTargets = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "VanishCam.lnk"),
    (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\VanishCam.lnk")
)
foreach ($LinkPath in $ShortcutTargets) {
    $Dir = Split-Path $LinkPath -Parent
    if (-not (Test-Path $Dir)) { New-Item -ItemType Directory -Path $Dir -Force | Out-Null }
    $Sc = $WshShell.CreateShortcut($LinkPath)
    $Sc.TargetPath = $PythonW
    $Sc.Arguments = "-s -m vanish_cam --gui"
    $Sc.WorkingDirectory = $RepoRoot
    $Sc.Description = "VanishCam - Disappear from video calls in a 3D cloud of smoke"
    $Sc.Save()
}

$ObsExe = Join-Path $env:ProgramFiles "obs-studio\bin\64bit\obs64.exe"
if (-not (Test-Path $ObsExe)) {
    Write-Host ""
    Write-Host "Note: OBS Studio not found (needed once for the virtual camera driver)." -ForegroundColor Yellow
    Write-Host "  Install: winget install OBSProject.OBSStudio"
    Write-Host "  Then open OBS once -> Start Virtual Camera -> Stop Virtual Camera -> close OBS."
}
Write-Host "Optional Voice Studio Virtual Mic: winget install VB-Audio.VBCABLE (then pick CABLE Output in Teams/Zoom)." -ForegroundColor DarkGray

Write-Host ""
Write-Host "Installed VanishCam shortcuts on Desktop and Start Menu." -ForegroundColor Green
Write-Host "Controls: [V] Vanish  [T] Gesture (Namaste/Peace/Wave)  [M] Mode  [E] Effect  [L] Leave Call"

if (-not $NoLaunch) {
    Start-Process -FilePath $PythonW -ArgumentList "-s", "-m", "vanish_cam", "--gui" -WorkingDirectory $RepoRoot
}
