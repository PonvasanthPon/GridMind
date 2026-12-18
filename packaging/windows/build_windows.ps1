# GRIDMIND Desktop v4.0.0 — turnkey Windows build & installer pipeline.
#
# Runs on Windows (GitHub Actions windows-latest or a developer workstation):
#   1. installs runtime dependencies + PyInstaller into a clean build venv
#   2. runs a headless Qt 6 smoke test (QT_QPA_PLATFORM=offscreen)
#   3. builds a standalone onedir bundle at dist\GRIDMIND\ including
#      data\feeders, data\models, configs, docs\handbook and LICENSE
#   4. compiles GRIDMIND_Setup.exe with Inno Setup 6 (ISCC.exe)
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File packaging\windows\build_windows.ps1
#   powershell -ExecutionPolicy Bypass -File packaging\windows\build_windows.ps1 -SkipInstaller
param(
    [string]$Python = "python",
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = (Resolve-Path (Join-Path $ScriptDir "..\..")).Path
Set-Location $Root

Write-Host "== GRIDMIND Desktop v4.0.0 Windows build ==" -ForegroundColor Cyan
Write-Host "Repository root: $Root"

if (-not (Test-Path (Join-Path $Root "requirements.txt"))) {
    throw "requirements.txt not found at $Root"
}
if (-not (Test-Path (Join-Path $Root "src\gridmind\desktop\__main__.py"))) {
    throw "Desktop entry point missing at src\gridmind\desktop\__main__.py"
}

Write-Host "`n[1/5] Installing runtime dependencies and PyInstaller..." -ForegroundColor Yellow
& $Python -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed" }
& $Python -m pip install -r (Join-Path $Root "requirements.txt") pyinstaller
if ($LASTEXITCODE -ne 0) { throw "dependency installation failed" }

Write-Host "`n[2/5] Running headless Qt 6 smoke test (QT_QPA_PLATFORM=offscreen)..." -ForegroundColor Yellow
$env:QT_QPA_PLATFORM = "offscreen"
$env:PYTHONPATH = (Join-Path $Root "src")
$smoke = @"
from PySide6.QtWidgets import QApplication
import PySide6, pyqtgraph
app = QApplication([])
from gridmind.desktop.worker import SimulationEngineBridge
bridge = SimulationEngineBridge(sync_mode=True)
states = []
bridge.snapshot_ready.connect(lambda b: states.append(b))
bridge.initialize('ieee13', 'scenario_a')
assert states and len(states[-1].topology.nodes) == 39, 'IEEE 13 topology smoke failed'
bridge.step_simulation(1)
bridge.shutdown()
print('QT6_SMOKE_OK', PySide6.__version__, pyqtgraph.__version__)
"@
& $Python -c $smoke
if ($LASTEXITCODE -ne 0) { throw "headless Qt 6 smoke test failed" }

Write-Host "`n[3/5] Building standalone PyInstaller bundle dist\GRIDMIND\..." -ForegroundColor Yellow
$Entry = Join-Path $Root "src\gridmind\desktop\__main__.py"
$PyInstallerArgs = @(
    "--noconfirm",
    "--clean",
    "--windowed",
    "--name", "GRIDMIND",
    "--paths", (Join-Path $Root "src"),
    "--add-data", "$Root\data\feeders;data\feeders",
    "--add-data", "$Root\data\models;data\models",
    "--add-data", "$Root\configs;configs",
    "--add-data", "$Root\docs\handbook;docs\handbook",
    "--add-data", "$Root\LICENSE;.",
    "--collect-all", "pyqtgraph",
    "--collect-all", "opendssdirect",
    "--hidden-import", "gridmind.desktop.app",
    "--hidden-import", "gridmind.desktop.__main__",
    $Entry
)
& $Python -m PyInstaller @PyInstallerArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

$BundleDir = Join-Path $Root "dist\GRIDMIND"
$ExePath = Join-Path $BundleDir "GRIDMIND.exe"
if (-not (Test-Path $ExePath)) { throw "Expected bundle executable missing: $ExePath" }
Write-Host "Bundle ready: $BundleDir"

Write-Host "`n[4/5] Locating Inno Setup 6 compiler (ISCC.exe)..." -ForegroundColor Yellow
$Candidates = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
)
$Iscc = $null
foreach ($Candidate in $Candidates) {
    if ($Candidate -and (Test-Path $Candidate)) { $Iscc = $Candidate; break }
}
if (-not $Iscc) {
    $OnPath = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
    if ($OnPath) { $Iscc = $OnPath.Source }
}

if ($SkipInstaller) {
    Write-Host "Skipping installer compilation (-SkipInstaller)." -ForegroundColor Yellow
    Write-Host "Standalone bundle available at: $BundleDir"
    exit 0
}
if (-not $Iscc) {
    throw "Inno Setup 6 (ISCC.exe) not found. Install it from https://jrsoftware.org/isdl.php or re-run with -SkipInstaller."
}

Write-Host "`n[5/5] Compiling GRIDMIND_Setup.exe with Inno Setup..." -ForegroundColor Yellow
$IssPath = Join-Path $ScriptDir "gridmind.iss"
& $Iscc $IssPath
if ($LASTEXITCODE -ne 0) { throw "Inno Setup compilation failed" }

$Installer = Join-Path $Root "dist\installer\GRIDMIND_Setup.exe"
if (-not (Test-Path $Installer)) { throw "Expected installer missing: $Installer" }
Write-Host "`nGRIDMIND_Setup.exe built successfully: $Installer" -ForegroundColor Green
