<#
.SYNOPSIS
    Sets up the simulated observatory on Windows. It runs in WSL (Linux inside Windows).

.DESCRIPTION
    Only the simulator needs WSL. Viewing, stacking and everything else in the app work without it.

    The script does this in the Linux distribution, by default Ubuntu 26.04:

      1. Installs the simulator's programs: INDI, PHD2, KStars, a star catalog and a few system tools.
      2. Makes a Python environment for them in the Linux user's home folder.
      3. Leaves a note in the Windows settings folder (.config\astrometrics in the user's folder),
         so that the app offers Simulated in Settings.

    It takes about 9 GB. WSL and the distribution must be there first. Once, in PowerShell:

        wsl --install -d Ubuntu-26.04

    Then open Ubuntu once and choose a user name. After that, run it from anywhere:

        powershell -ExecutionPolicy Bypass -File build\windows\setup_simulator.ps1 [-Distribution <name>]

    Running it again is safe. Run it again after an update that changes the Python packages.
#>
param([string]$Distribution = "Ubuntu-26.04")

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$env:WSL_UTF8 = "1"   # without this, wsl.exe lists its distributions in UTF-16

if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    Write-Host "WSL is not on this computer. Install it with: wsl --install -d $Distribution" -ForegroundColor Red
    exit 1
}
$Installed = @(& wsl.exe --list --quiet | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if ($Installed -notcontains $Distribution) {
    Write-Host "WSL has no distribution called $Distribution. Install it with: wsl --install -d $Distribution" -ForegroundColor Red
    if ($Installed) { Write-Host "Or name one of yours with -Distribution: $($Installed -join ', ')" -ForegroundColor Red }
    exit 1
}
$User = (& wsl.exe --distribution $Distribution --exec id -un | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $User) { throw "$Distribution does not start in WSL." }
if ($User -eq "root") {
    Write-Host "$Distribution has no user yet. Open it once from the Start menu, choose a user name, and try again." -ForegroundColor Red
    exit 1
}

Write-Host "Installing the simulator's programs in $Distribution (about 9 GB)..." -ForegroundColor Cyan
& wsl.exe --distribution $Distribution --user root --cd $Root --exec bash build/linux/setup_wsl_simulator.sh packages $User
if ($LASTEXITCODE -ne 0) { throw "Installing the simulator's programs failed." }

Write-Host "Setting up Python for $User in $Distribution..." -ForegroundColor Cyan
& wsl.exe --distribution $Distribution --cd $Root --exec bash build/linux/setup_wsl_simulator.sh environment
if ($LASTEXITCODE -ne 0) { throw "Setting up Python in $Distribution failed." }

# The app's launcher reads this note (simulator/windows_launch.py). Without it, it never starts WSL.
$ConfigHome = if ($env:XDG_CONFIG_HOME) { $env:XDG_CONFIG_HOME } else { Join-Path $env:USERPROFILE ".config" }
$NoteDir = Join-Path $ConfigHome "astrometrics"
New-Item -ItemType Directory -Force $NoteDir | Out-Null
[System.IO.File]::WriteAllText((Join-Path $NoteDir "wsl_simulator.json"), (@{ distribution = $Distribution } | ConvertTo-Json))

Write-Host "Done. Start Astrometrics again, then set Observatory source to Simulated in Settings." -ForegroundColor Green
