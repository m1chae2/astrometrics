<#
.SYNOPSIS
    Installs the Astrometrics Windows installer, checks the installed app, and removes it again.

.DESCRIPTION
    Windows counterpart of build/linux/test_install.sh. CI runs it after build_astrometrics.ps1;
    it can also be run by hand on a test PC. It does this:

      1. Runs the installer silently (/S). It installs for the current user, with no
         administrator rights, into %LOCALAPPDATA%\Programs\astrometrics.
      2. Checks the install folder, astrometrics.exe, the bundled backend.exe and its launcher, the data files the
         backend reads (the constellation lines, the bright star catalog, the spectroscopy data)
         and the entry in "Installed apps" (the uninstall entry in the registry).
      3. Writes a marker file into the app's data folder, %LOCALAPPDATA%\Astrometrics.
      4. Starts the installed backend, as the app does, on its own port and waits until /api/ready says it is ready.
      5. Runs the uninstaller silently and waits until the install folder is gone.
      6. Checks that the data folder and the marker file are still there (uninstalling must never
         remove the user's data), then removes only the marker file.

    It stops with a non-zero exit code and a message at the first failed check. The backend it
    started is always stopped.

    Usage:
        powershell -ExecutionPolicy Bypass -File build\windows\test_install.ps1 [-Installer <path>] [-Port <number>]

    Without -Installer it uses the newest out\electron-builder\Astrometrics-Setup-*.exe, where
    build_astrometrics.ps1 writes it. -Port is the port the backend is started on (default 5006),
    so the check does not clash with an app that is already running on port 5000.
#>
param(
    [string]$Installer = "",
    [int]$Port = 5006
)

$ErrorActionPreference = "Stop"
# Windows PowerShell's progress bar slows Invoke-WebRequest down many times over.
$ProgressPreference = "SilentlyContinue"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root

$InstallDir = Join-Path $env:LOCALAPPDATA "Programs\astrometrics"
$DataDir = Join-Path $env:LOCALAPPDATA "Astrometrics"
$UninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall"

# Writes one progress line.
function Write-Log([string]$Message) { Write-Host "[test_install] $Message" -ForegroundColor Cyan }

# Writes one passed check.
function Write-Pass([string]$Message) { Write-Host "[test_install] OK: $Message" -ForegroundColor Green }

# Stops the test with a message.
function Stop-Test([string]$Message) { throw "[test_install] ERROR: $Message" }

# Stops the test when a file or folder does not exist, and reports it when it does.
function Assert-Path([string]$Path, [string]$What) {
    if (-not (Test-Path $Path)) { Stop-Test "$What not found at $Path" }
    Write-Pass "$What found at $Path"
}

# Returns the uninstall registry entries whose display name starts with Astrometrics.
function Get-UninstallEntry {
    if (-not (Test-Path $UninstallKey)) { return @() }
    return @(Get-ChildItem $UninstallKey | ForEach-Object { Get-ItemProperty $_.PSPath } |
        Where-Object { $_.PSObject.Properties["DisplayName"] -and $_.DisplayName -like "Astrometrics*" })
}

# Waits until a test is true or the time runs out; returns whether the test became true.
function Wait-Until([scriptblock]$Test, [int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (& $Test) { return $true }
        Start-Sleep -Seconds 1
    }
    return [bool](& $Test)
}

# Asks the backend once whether it is ready; returns $true only for {"ready": true}.
function Test-BackendReady {
    try {
        $answer = Invoke-RestMethod -UseBasicParsing "http://127.0.0.1:$Port/api/ready" -TimeoutSec 2
        return ($answer.ready -eq $true)
    } catch {
        return $false
    }
}

# 1. Find the installer and run it silently.
if (-not $Installer) {
    $newest = Get-ChildItem (Join-Path $Root "out\electron-builder") -Filter "Astrometrics-Setup-*.exe" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $newest) { Stop-Test "No installer found under out\electron-builder. Run build\windows\build_astrometrics.ps1 first." }
    $Installer = $newest.FullName
}
if (-not (Test-Path $Installer)) { Stop-Test "Installer not found: $Installer" }
$Installer = (Resolve-Path $Installer).Path

Write-Log "Installing $Installer ..."
$setup = Start-Process $Installer -ArgumentList "/S" -PassThru -Wait
if ($setup.ExitCode -ne 0) { Stop-Test "The installer failed (exit code $($setup.ExitCode))." }
if (-not (Wait-Until { Test-Path (Join-Path $InstallDir "astrometrics.exe") } 60)) {
    Stop-Test "astrometrics.exe did not appear in $InstallDir within 60 s."
}

# 2. What the installer must have put in place.
Write-Log "Checking the installation..."
$BackendDir = Join-Path $InstallDir "resources\app\dist\backend"
$Internal = Join-Path $BackendDir "_internal"
$BackendExe = Join-Path $BackendDir "backend.exe"
Assert-Path $InstallDir "Install folder"
Assert-Path (Join-Path $InstallDir "astrometrics.exe") "The app (astrometrics.exe)"
Assert-Path $BackendExe "The bundled backend (backend.exe)"
$LauncherExe = Join-Path $BackendDir "launcher.exe"
$SimulatorSource = Join-Path (Split-Path $BackendDir) "simulator-source"
Assert-Path $LauncherExe "The launcher (launcher.exe)"
Assert-Path (Join-Path $SimulatorSource "simulator\run_in_wsl.sh") "The simulator's source"
Assert-Path (Join-Path $SimulatorSource "build\windows\setup_simulator.ps1") "The simulator's setup"
Assert-Path (Join-Path $Internal "backend\services\data\constellation_lines.json") "The constellation lines"
Assert-Path (Join-Path $Internal "wayfindinglib\drivers\catalog\bright_star_catalog.sqlite") "The bright star catalog"
Assert-Path (Join-Path $Internal "astrometricslib\pipelines\spectroscopy\data") "The spectroscopy data"
$entries = Get-UninstallEntry
if ($entries.Count -eq 0) { Stop-Test "No uninstall entry named Astrometrics under $UninstallKey." }
Write-Pass "Uninstall entry found: $($entries[0].DisplayName)"

# 3. A marker file in the data folder, to check that uninstalling keeps the user's data.
New-Item -ItemType Directory -Force $DataDir | Out-Null
$Marker = Join-Path $DataDir "test_install_marker_$PID.txt"
Set-Content -Path $Marker -Value "Written by build\windows\test_install.ps1; uninstalling must keep it." -Encoding utf8
Write-Pass "Marker file written to $Marker"

# 4. Start the installed backend and wait until it says it is ready.
Write-Log "Starting the installed backend on port $Port ..."
if (Test-BackendReady) { Stop-Test "Something already answers on port $Port. Pick another port with -Port." }
$LogBase = Join-Path ([System.IO.Path]::GetTempPath()) "astrometrics-test-install-$PID"
$env:ASTROMETRICS_PORT = "$Port"
$backend = $null
$ready = $false
try {
    $backend = Start-Process $LauncherExe -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput "$LogBase.out.log" -RedirectStandardError "$LogBase.err.log"
    $started = Get-Date
    $ready = Wait-Until { (Test-BackendReady) -or $backend.HasExited } 120
    $ready = $ready -and -not $backend.HasExited -and (Test-BackendReady)
    if ($ready) { Write-Pass ("The installed backend is ready after {0:N0} s." -f ((Get-Date) - $started).TotalSeconds) }
} finally {
    if ($backend -and -not $backend.HasExited) { & taskkill /PID $backend.Id /T /F 2>&1 | Out-Null }
    Remove-Item Env:\ASTROMETRICS_PORT -ErrorAction SilentlyContinue
}
if (-not $ready) {
    Write-Host "--- backend error output (last 40 lines) ---"
    Get-Content "$LogBase.err.log" -Tail 40 -ErrorAction SilentlyContinue
    Stop-Test "The installed backend did not report ready on port $Port within 120 s."
}

# 5. Uninstall silently. The NSIS uninstaller copies itself to a temporary folder and returns at
# once, so wait until the install folder is gone.
$Uninstaller = Get-ChildItem $InstallDir -Filter "Uninstall*.exe" | Select-Object -First 1
if (-not $Uninstaller) { Stop-Test "No uninstaller (Uninstall*.exe) in $InstallDir." }
Write-Log "Uninstalling with $($Uninstaller.FullName) ..."
$removal = Start-Process $Uninstaller.FullName -ArgumentList "/S" -PassThru -Wait
if ($removal.ExitCode -ne 0) { Stop-Test "The uninstaller failed (exit code $($removal.ExitCode))." }
if (-not (Wait-Until { -not (Test-Path $InstallDir) } 120)) {
    Stop-Test "The install folder $InstallDir is still there 120 s after uninstalling."
}
Write-Pass "The install folder was removed."
if ((Get-UninstallEntry).Count -ne 0) { Stop-Test "The uninstall entry is still under $UninstallKey." }
Write-Pass "The uninstall entry was removed."

# 6. The user's data must survive the uninstall.
if (-not (Test-Path $DataDir)) { Stop-Test "Uninstalling removed the data folder $DataDir." }
if (-not (Test-Path $Marker)) { Stop-Test "Uninstalling removed the marker file $Marker from the data folder." }
Write-Pass "The data folder and the marker file are still there."
Remove-Item $Marker -Force

Write-Log "Installation test completed successfully."
