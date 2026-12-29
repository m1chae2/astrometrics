<#
.SYNOPSIS
    Sets up the simulated observatory on Windows. It runs in WSL (Linux inside Windows).

.DESCRIPTION
    Only the simulator needs WSL. Viewing, stacking and everything else in the app work without it.

    Settings runs this script when the user presses Set Up Simulator. It can also be run by hand:

        powershell -ExecutionPolicy Bypass -File build\windows\setup_simulator.ps1 [-Distribution <name>]

    The script does this:

      1. Installs WSL if it is not there. Windows asks for permission, and may need a restart.
      2. Makes a Linux system (a WSL "distribution") called Astrometrics, from Ubuntu 26.04, with a
         user of its own. Your other distributions are not touched. With -Distribution it uses one of
         yours instead, which must have a user.
      3. Installs the simulator's programs in it: INDI, PHD2, KStars, a star catalog and system tools.
      4. Makes a Python environment for them in the Linux user's home folder.
      5. Leaves a note in the Windows settings folder (.config\astrometrics in the user's folder),
         so that the app offers Simulated in Settings.

    It takes about 9 GB. Running it again is safe: it only adds what is missing. Run it again after an
    update that changes the Python packages. To remove everything it made in WSL:

        wsl --unregister Astrometrics

    The app reads the lines that start with "STEP: " and "ERROR: ". Exit codes: 0 when all is done,
    3010 when Windows must restart first (then run it again), and 1 when something failed.
#>
param([string]$Distribution = "")

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$OwnDistribution = "Astrometrics"
$LinuxUser = "astrometrics"
$NeededGigabytes = 12   # 9 GB in the end, and room for the downloads
$RestartNeeded = 3010   # Windows' own code for "done, but restart first"
$env:WSL_UTF8 = "1"     # without this, wsl.exe writes its own messages in UTF-16

# Says what the script does now.
function Write-Step([string]$Message) { Write-Host "STEP: $Message" }

# Says what went wrong and ends the script.
function Stop-Setup([string]$Message) { Write-Host "ERROR: $Message"; exit 1 }

# Says whether WSL can run a distribution.
function Test-Wsl {
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { return $false }
    $null = & wsl.exe --status
    return ($LASTEXITCODE -eq 0)
}

# Gives the names of the distributions.
function Get-Distributions { return @(& wsl.exe --list --quiet | ForEach-Object { "$_".Trim() } | Where-Object { $_ }) }

$ConfigHome = if ($env:XDG_CONFIG_HOME) { $env:XDG_CONFIG_HOME } else { Join-Path $env:USERPROFILE ".config" }
$Note = Join-Path $ConfigHome "astrometrics\wsl_simulator.json"
if (-not $Distribution -and (Test-Path $Note)) {
    # An earlier setup may have used one of the user's own.
    try { $Distribution = [string](Get-Content -Raw $Note | ConvertFrom-Json).distribution } catch { $Distribution = "" }
}
if (-not $Distribution) { $Distribution = $OwnDistribution }

# 1. WSL.
if (-not (Test-Wsl)) {
    Write-Step "Installing WSL. Windows asks for your permission"
    try {
        $install = Start-Process wsl.exe -ArgumentList "--install", "--no-distribution" -Verb RunAs -Wait -PassThru
    } catch {
        Stop-Setup "WSL was not installed, because Windows did not get permission."
    }
    if (-not (Test-Wsl)) {
        if ($install.ExitCode -notin 0, $RestartNeeded) { Stop-Setup "Windows could not install WSL (exit code $($install.ExitCode))." }
        Write-Host "Restart Windows, then run this again."
        exit $RestartNeeded
    }
}

# 2. The distribution and its user.
$Installed = Get-Distributions
if ($Installed -notcontains $Distribution) {
    if ($Distribution -ne $OwnDistribution) {
        Stop-Setup "WSL has no distribution called $Distribution. It has: $($Installed -join ', ')"
    }
    $Free = [math]::Floor((Get-PSDrive ($env:LOCALAPPDATA.Substring(0, 1))).Free / 1GB)
    if ($Free -lt $NeededGigabytes) { Stop-Setup "The simulator needs $NeededGigabytes GB of free space, and there are $Free GB." }
    Write-Step "Downloading Ubuntu"
    & wsl.exe --install Ubuntu-26.04 --name $OwnDistribution --no-launch
    if ($LASTEXITCODE -ne 0) { Stop-Setup "Ubuntu could not be installed in WSL. An old WSL can be the reason: run wsl --update and try again." }
}
$User = (& wsl.exe --distribution $Distribution --exec id -un | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $User) { Stop-Setup "$Distribution does not start in WSL." }
if ($User -eq "root") {
    if ($Distribution -ne $OwnDistribution) {
        Stop-Setup "$Distribution has no user yet. Open it once from the Start menu and choose a user name."
    }
    & wsl.exe --distribution $Distribution --user root --exec sh -c "id $LinuxUser >/dev/null 2>&1 || useradd --create-home --shell /bin/bash $LinuxUser"
    if ($LASTEXITCODE -ne 0) { Stop-Setup "The Linux user could not be made." }
    & wsl.exe --manage $Distribution --set-default-user $LinuxUser
    if ($LASTEXITCODE -ne 0) { Stop-Setup "The Linux user could not be chosen." }
    $User = $LinuxUser
}

# 3. The programs.
Write-Step "Installing INDI, PHD2 and KStars (the longest step)"
& wsl.exe --distribution $Distribution --user root --cd $Root --exec bash build/linux/setup_wsl_simulator.sh packages $User
if ($LASTEXITCODE -ne 0) { Stop-Setup "Installing the simulator's programs failed. Check the network and try again." }

# 4. Python.
Write-Step "Setting up Python"
& wsl.exe --distribution $Distribution --user $User --cd $Root --exec bash build/linux/setup_wsl_simulator.sh environment
if ($LASTEXITCODE -ne 0) { Stop-Setup "Setting up Python in $Distribution failed. Check the network and try again." }

# 5. The app's launcher reads this note (simulator/windows_launch.py). Without it, it never starts WSL.
New-Item -ItemType Directory -Force (Split-Path $Note) | Out-Null
[System.IO.File]::WriteAllText($Note, (@{ distribution = $Distribution } | ConvertTo-Json))
Write-Host "Done. In Astrometrics, set Observatory source to Simulated in Settings." -ForegroundColor Green
