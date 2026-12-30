<#
.SYNOPSIS
    Sets up Astrometrics for native Windows: a Python virtual environment and the Node packages.

.DESCRIPTION
    Installs uv (the Python package manager) if it is missing, installs Python 3.15 with it,
    creates `.venv-win` (not `.venv`, which the Ubuntu/WSL side of this checkout may already use),
    installs the project into it with the package versions pinned in uv.lock, builds the compiled spectrum fit and PyIndi, the telescope connection (both need the Visual Studio C++ Build Tools), seeds the local config file, sets up Siril and GraXpert
    (the stacking and gradient-removal programs: those on the computer are used, and a missing one is
    downloaded from its own project and checked against a pinned checksum), downloads Siril's Gaia astrometry catalog (about 1.5 GB, checked the
    same way), downloads the offline star catalogs (Skiff MK types, IAU star names and the AAVSO variable star index, about 1.1 GB), runs `npm ci` (the Node packages in package-lock.json), and builds the UI MCP server in ui\mcp.
    At the end it warns when Windows long paths are turned off, and says how to turn them on.
    No Python install is needed beforehand. Run it from anywhere:

        powershell -ExecutionPolicy Bypass -File build\windows\setup_windows.ps1
#>

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $ProjectRoot
$VenvDir = Join-Path $ProjectRoot ".venv-win"

Write-Host "Setting up Astrometrics for Windows in $ProjectRoot" -ForegroundColor Cyan

# The Python version, and the uv version from .tool-versions (the one place it
# is pinned; CI and build/linux/setup_venv.sh read the same file).
$PythonVersion = "3.15"
$UvLine = Get-Content (Join-Path $ProjectRoot ".tool-versions") | Where-Object { $_ -match '^uv\s+(\S+)' } | Select-Object -First 1
if (-not $UvLine) { throw "No uv version in .tool-versions." }
$UvVersion = ($UvLine -split '\s+')[1]

# 0. Node.js, which this script does not install. It is checked before the large downloads.
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Host "Node.js / npm not found. Install it with: winget install OpenJS.NodeJS.LTS" -ForegroundColor Red
    exit 1
}

# 1. Find uv, or install it with uv's own installer into %USERPROFILE%\.local\bin.
$Uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $Uv) {
    $Uv = Join-Path $env:USERPROFILE ".local\bin\uv.exe"
    if (-not (Test-Path $Uv)) {
        Write-Host "Installing uv $UvVersion ..." -ForegroundColor Yellow
        $env:UV_INSTALL_DIR = Split-Path $Uv
        powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/$UvVersion/install.ps1 | iex"
        if (-not (Test-Path $Uv)) { throw "Installing uv failed. See https://docs.astral.sh/uv/getting-started/installation/" }
    }
}

# 1b. A uv older than the pinned one refuses this project (pyproject.toml sets the lowest
# version). Update it to the pinned version with uv's own updater, or, for a uv that was not
# installed by uv's installer (winget, pip), install the pinned one into %USERPROFILE%\.local\bin.
$UvFound = ((& $Uv --version) -split '\s+')[1] -replace '[^0-9.].*$', ''
if ([version]$UvFound -lt [version]$UvVersion) {
    Write-Host "uv $UvFound is older than $UvVersion; updating it..." -ForegroundColor Yellow
    & $Uv self update $UvVersion
    if ($LASTEXITCODE -ne 0) {
        $Uv = Join-Path $env:USERPROFILE ".local\bin\uv.exe"
        $env:UV_INSTALL_DIR = Split-Path $Uv
        powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/$UvVersion/install.ps1 | iex"
        if (-not (Test-Path $Uv)) { throw "Updating uv to $UvVersion failed. See https://docs.astral.sh/uv/getting-started/installation/" }
    }
}
Write-Host "Using $(& $Uv --version)" -ForegroundColor Cyan

# 2. Python 3.15 from uv's own builds (kept if already installed).
& $Uv python install $PythonVersion
if ($LASTEXITCODE -ne 0) { throw "Installing Python $PythonVersion with uv failed." }

# A .venv-win made by an older version of this script used the Python from python.org.
# uv writes a "uv = <version>" line in pyvenv.cfg; a .venv-win without it is replaced.
$VenvCfg = Join-Path $VenvDir "pyvenv.cfg"
if ((Test-Path $VenvCfg) -and -not (Select-String -Path $VenvCfg -Pattern "^uv = " -Quiet)) {
    Write-Host "$VenvDir was not made by uv; replacing it." -ForegroundColor Yellow
    Remove-Item -Recurse -Force $VenvDir
}

# 3. Install the project (editable) with the MCP extra, with exactly the versions in uv.lock.
# The build group adds setuptools for step 3b; the other development groups are left out.
# UV_PROJECT_ENVIRONMENT points uv at .venv-win instead of .venv.
Write-Host "Installing Python packages..." -ForegroundColor Yellow
$env:UV_PROJECT_ENVIRONMENT = $VenvDir
& $Uv sync --locked --managed-python --python $PythonVersion --extra mcp --no-default-groups --group build
if ($LASTEXITCODE -ne 0) { throw "uv sync failed. If pyproject.toml changed, run 'uv lock' and try again." }
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

# 3b. Build the compiled spectrum trail fit (_extractor_c). The spectrum extractor has no
# Python fallback. The build needs the Visual Studio Build Tools ("Desktop development with C++").
Write-Host "Building the compiled spectrum fit..." -ForegroundColor Yellow
& $VenvPython (Join-Path $ProjectRoot "build\packaging\build_extractor_c.py")
if ($LASTEXITCODE -ne 0) {
    Write-Host "Install the Visual Studio Build Tools with: winget install Microsoft.VisualStudio.2022.BuildTools --override ""--passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended""" -ForegroundColor Yellow
    throw "Building the compiled spectrum fit failed."
}

# 3c. PyIndi, which talks to the telescope. As on Linux, a failed build is a warning: without it
# the app uses a stand-in that never connects.
Write-Host "Building PyIndi (telescope control)..." -ForegroundColor Yellow
$env:UV = $Uv
& $VenvPython (Join-Path $ProjectRoot "build\packaging\build_pyindi.py")
if ($LASTEXITCODE -ne 0) { Write-Host "WARNING: PyIndi could not be built, so the app cannot reach a telescope." -ForegroundColor Yellow }

# 4. Seed the machine-specific config from the tracked template.
$Config = Join-Path $ProjectRoot "astrometricslib\astrometrics.config.toml"
$Template = Join-Path $ProjectRoot "astrometricslib\astrometrics.config.example.toml"
if (-not (Test-Path $Config) -and (Test-Path $Template)) {
    Copy-Item $Template $Config
    Write-Host "Created $Config - edit it to set frames_path." -ForegroundColor Yellow
}

# 5. Siril (stacking) and GraXpert (gradient removal). The user's own Siril, and the GraXpert set in
# Siril's preferences, are used. Only one that is missing is downloaded from its own project,
# checked against its pinned checksum and unpacked into the data folder.
Write-Host "Setting up Siril and GraXpert..." -ForegroundColor Yellow
$env:PYTHONPATH = $ProjectRoot
& $VenvPython -m astrometricslib.scripts.set_up_programs
if ($LASTEXITCODE -ne 0) { throw "Setting up Siril or GraXpert failed." }

# 5b. Siril's Gaia astrometry catalog (about 1.5 GB), which its plate solver reads: downloaded,
# decompressed and checked against a pinned size and checksum. Already installed and matching: kept.
Write-Host "Setting up Siril's Gaia astrometry catalog (about 1.5 GB)..." -ForegroundColor Yellow
& $VenvPython -m astrometricslib.scripts.set_up_siril_catalog
if ($LASTEXITCODE -ne 0) { throw "Setting up Siril's Gaia astrometry catalog failed." }

# 5c. The offline star catalogs the pipelines read before asking the internet: Skiff MK spectral
# types (97 MB), the IAU star names (70 kB), the AAVSO variable star index VSX (about 1 GB) and
# lists of galaxies, nebulae and bright stars (about 70 MB).
# A file already installed and good is kept. A source that cannot be reached is a warning, not a
# stop: the pipelines then ask the online services for what they lack.
Write-Host "Setting up the offline star catalogs (about 1.1 GB)..." -ForegroundColor Yellow
& $VenvPython -m astrometricslib.scripts.set_up_offline_catalogs
if ($LASTEXITCODE -ne 0) { Write-Host "Some offline catalogs could not be set up. Run the step again later: python -m astrometricslib.scripts.set_up_offline_catalogs" -ForegroundColor Yellow }

# 6. Node packages.
Write-Host "Installing Node packages..." -ForegroundColor Yellow
# --ignore-scripts: the project's "prepare" script is POSIX shell (pre-commit hook install), which
# cmd.exe cannot run. Electron's own download step is run by hand below instead.
npm ci --ignore-scripts
if ($LASTEXITCODE -ne 0) { throw "npm ci failed." }
if (-not (Test-Path "node_modules\electron\dist\electron.exe")) {
    node node_modules\electron\install.js
    if ($LASTEXITCODE -ne 0) { throw "Electron download failed." }
}

# 7. The UI MCP server (ui/mcp) has its own packages and must be compiled; .mcp.json runs
# ui\mcp\dist\index.js. Without this, Claude Code shows the "astrometrics-ui" server as failed.
Write-Host "Building the UI MCP server..." -ForegroundColor Yellow
Push-Location (Join-Path $ProjectRoot "ui\mcp")
try {
    npm ci --ignore-scripts --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "npm ci in ui\mcp failed." }
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "Building the UI MCP server failed." }
} finally {
    Pop-Location
}

# 8. Long paths. Windows limits a path to 260 characters unless long paths are turned on, and a
# library on Google Drive (G:\My Drive\Library\lights\<target>\<telescope>\<camera>\...) plus
# Siril's file names can pass that. Turning them on needs administrator rights, so this only
# warns and says how; it changes nothing.
$LongPaths = (Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" -Name LongPathsEnabled -ErrorAction SilentlyContinue).LongPathsEnabled
if ($LongPaths -ne 1) {
    Write-Host "Long paths are turned off on this computer. Paths longer than 260 characters," -ForegroundColor Yellow
    Write-Host "for example deep folders in a Google Drive library, can then fail to open." -ForegroundColor Yellow
    Write-Host "To turn them on, run this once in PowerShell as administrator, then restart:" -ForegroundColor Yellow
    Write-Host '    New-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" -Name LongPathsEnabled -Value 1 -PropertyType DWORD -Force' -ForegroundColor Yellow
}

Write-Host "Setup complete. Next: build\windows\install_desktop_icon.ps1" -ForegroundColor Green
