<#
.SYNOPSIS
    Builds the Astrometrics Windows installer.

.DESCRIPTION
    Windows counterpart of build/linux/build_astrometrics.sh. The installer carries everything the
    app needs to run: the Electron window, the built UI, and the Python backend bundled by
    PyInstaller as one program (dist\backend\backend.exe). The Python packages come from uv.lock,
    so a release can be rebuilt with exactly the same versions. Installing it runs no Python or pip
    on the user's computer.

    Steps: Node packages (package-lock.json), Aladin Lite, the UI (Vite), the backend (PyInstaller,
    in a build-only environment .venv-build-win made from uv.lock), a check that the bundled backend
    starts and answers, and the installer (electron-builder, from build\windows\electron-builder.yml).

    Needs Node.js 26, uv and the Visual Studio C++ Build Tools (for the compiled spectrum fit
    and PyIndi, the telescope connection).

    Usage:
        powershell -ExecutionPolicy Bypass -File build\windows\build_astrometrics.ps1 [-SkipBackend]

    -SkipBackend reuses an existing dist\backend. The installer is written to out\electron-builder.
#>
param(
    [switch]$SkipBackend
)

$ErrorActionPreference = "Stop"
# Windows PowerShell's download progress bar slows Invoke-WebRequest down many times over.
$ProgressPreference = "SilentlyContinue"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root

# Writes one progress line.
function Write-Log([string]$Message) { Write-Host "[build_astrometrics] $Message" -ForegroundColor Cyan }

# Stops the build with a message.
function Stop-Build([string]$Message) { throw "[build_astrometrics] ERROR: $Message" }

# Runs a native program and stops the build when it fails.
function Invoke-Checked([string]$What, [scriptblock]$Command) {
    & $Command
    if ($LASTEXITCODE -ne 0) { Stop-Build "$What failed (exit code $LASTEXITCODE)." }
}

$BackendExe = Join-Path $Root "dist\backend\backend.exe"
$BuildVenv = Join-Path $Root ".venv-build-win"
$PythonVersion = "3.15"

# 1. Prerequisites.
Write-Log "[1/7] Checking prerequisites..."
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { Stop-Build "Node.js not found. Install it with: winget install OpenJS.NodeJS.LTS" }
$NodeMajor = [int]((node --version).TrimStart('v').Split('.')[0])
if ($NodeMajor -lt 26) { Stop-Build "Node.js 26 or newer is needed; found $(node --version). Update it with: winget install OpenJS.NodeJS.LTS" }
$Uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $Uv) { $Uv = Join-Path $env:USERPROFILE ".local\bin\uv.exe" }
if (-not (Test-Path $Uv)) { Stop-Build "uv not found. Run build\windows\setup_windows.ps1 first." }
if (-not (Test-Path "uv.lock")) { Stop-Build "uv.lock not found in $Root." }
$Version = (Get-Content package.json -Raw | ConvertFrom-Json).version

# 2. Node packages, exactly as in package-lock.json. --ignore-scripts: the "prepare" script is
# POSIX shell, which Windows cannot run; Electron's own download step is run by hand instead.
Write-Log "[2/7] Installing Node packages..."
Invoke-Checked "npm ci" { npm ci --ignore-scripts --no-audit --no-fund }
Invoke-Checked "The Electron download" { node node_modules\electron\install.js }

# 3. Aladin Lite, the sky viewer the app loads from its own files (as build/packaging/fetch_aladin.sh).
Write-Log "[3/7] Fetching Aladin Lite..."
$AladinDir = Join-Path $Root "public\aladin"
New-Item -ItemType Directory -Force $AladinDir | Out-Null
Invoke-WebRequest -UseBasicParsing "https://aladin.cds.unistra.fr/AladinLite/api/v3/latest/aladin.js" `
    -OutFile (Join-Path $AladinDir "aladin.js")

# 4. The UI. Vite writes it to dist\ and empties that folder first, so this runs before the
# backend build, which also writes to dist\. With -SkipBackend the existing dist\backend is moved
# aside while Vite runs and put back afterwards.
Write-Log "[4/7] Building the UI (Vite)..."
$KeptBackend = Join-Path $Root "out\kept-backend"
if ($SkipBackend -and (Test-Path (Split-Path $BackendExe))) {
    if (Test-Path $KeptBackend) { Remove-Item -Recurse -Force $KeptBackend }
    New-Item -ItemType Directory -Force (Split-Path $KeptBackend) | Out-Null
    Move-Item (Split-Path $BackendExe) $KeptBackend
}
try {
    Invoke-Checked "The UI build" { npm run build }
} finally {
    if (Test-Path $KeptBackend) { Move-Item $KeptBackend (Split-Path $BackendExe) }
}

# 5. The Python backend as one program, from the packages in uv.lock. It is built in its own
# environment, .venv-build-win, so that the PyInstaller packages never mix into .venv-win, which
# setup_windows.ps1 keeps to what the app needs.
if ($SkipBackend) {
    Write-Log "[5/7] Skipping the backend build (-SkipBackend)."
    if (-not (Test-Path $BackendExe)) { Stop-Build "-SkipBackend was given, but $BackendExe does not exist." }
} else {
    Write-Log "[5/7] Building the backend (PyInstaller)..."
    $env:UV_PROJECT_ENVIRONMENT = $BuildVenv
    Invoke-Checked "uv sync" { & $Uv sync --locked --managed-python --python $PythonVersion --extra mcp --no-default-groups --group build --group package }
    $BuildPython = Join-Path $BuildVenv "Scripts\python.exe"
    # The compiled spectrum fit (_extractor_c), which PyInstaller then bundles.
    Invoke-Checked "Building the compiled spectrum fit" { & $BuildPython build\packaging\build_extractor_c.py }
    # PyIndi, which talks to the telescope. PyInstaller bundles it as on Linux.
    $env:UV = $Uv
    Invoke-Checked "Building PyIndi" { & $BuildPython build\packaging\build_pyindi.py }
    Invoke-Checked "PyInstaller" { & $BuildPython -m PyInstaller backend\backend.spec --noconfirm --clean --workpath out\pyinstaller }
    if (-not (Test-Path $BackendExe)) { Stop-Build "PyInstaller did not produce $BackendExe." }
}

# 5b. The source that the simulator runs in WSL, when the user sets it up. Only files that Git
# tracks, without the tests.
Write-Log "Copying the simulator's source..."
$SourceDir = Join-Path $Root "dist\simulator-source"
if (Test-Path $SourceDir) { Remove-Item -Recurse -Force $SourceDir }
$SourceFiles = @(& git ls-files -- astrometricslib wayfindinglib backend simulator mcp_servers build/linux/setup_wsl_simulator.sh `
    build/windows/setup_simulator.ps1 build/packaging/build_extractor_c.py pyproject.toml uv.lock .tool-versions LICENSE README.md |
    Where-Object { $_ -notmatch '/tests?/' })
if ($LASTEXITCODE -ne 0 -or $SourceFiles.Count -lt 100) { Stop-Build "The simulator's source could not be listed with Git." }
foreach ($file in $SourceFiles) {
    $target = Join-Path $SourceDir $file
    New-Item -ItemType Directory -Force (Split-Path $target) | Out-Null
    # Linux cannot run a script with Windows line endings, which Git may have written.
    if ($file -match '\.(sh|py|toml|lock|json)$|tool-versions$') {
        $text = [System.IO.File]::ReadAllText((Join-Path $Root $file)).Replace("`r`n", "`n")
        [System.IO.File]::WriteAllText($target, $text)
    } else {
        Copy-Item -LiteralPath (Join-Path $Root $file) $target
    }
}

# 6. Start the bundled backend once, as the app does, with its launcher, and wait for it to answer, so a program that cannot start is
# caught here and not on a user's computer.
Write-Log "[6/7] Checking that the bundled backend starts..."
$CheckPort = 5005
$env:ASTROMETRICS_PORT = "$CheckPort"
$CheckLog = Join-Path $Root "out\backend-check.log"
New-Item -ItemType Directory -Force (Split-Path $CheckLog) | Out-Null
$backend = Start-Process (Join-Path (Split-Path $BackendExe) "launcher.exe") -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput $CheckLog -RedirectStandardError "$CheckLog.err"
$started = $false
try {
    $deadline = (Get-Date).AddSeconds(120)
    while ((Get-Date) -lt $deadline -and -not $backend.HasExited) {
        try {
            Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$CheckPort/" -TimeoutSec 2 | Out-Null
            $started = $true
            break
        } catch {
            Start-Sleep -Seconds 1
        }
    }
} finally {
    & taskkill /PID $backend.Id /T /F 2>&1 | Out-Null
    Remove-Item Env:\ASTROMETRICS_PORT
}
if (-not $started) { Stop-Build "The bundled backend did not answer on port $CheckPort within 120 s. See $CheckLog.err" }
Write-Log "The bundled backend answered."

# 6b. Run the bundle check: the spectrum packages (specutils, asdf, dust_extinction) and PyIndi
# import and work inside the bundle. The backend loads them lazily, so starting it does not prove this.
Write-Log "Checking that the spectrum packages and PyIndi work in the bundle..."
$BundleCheck = Join-Path (Split-Path $BackendExe) "bundle_check.exe"
& $BundleCheck --telescope
if ($LASTEXITCODE -ne 0) { Stop-Build "The bundle check failed: see the line above." }

# 7. The installer, made by electron-builder (see build\windows\electron-builder.yml). It packages
# the app into out\electron-builder\win-unpacked, then wraps that in an NSIS installer.
Write-Log "[7/7] Making the installer (electron-builder)..."
Invoke-Checked "electron-builder" { npx electron-builder --win nsis --x64 --config build\windows\electron-builder.yml }
$Unpacked = Join-Path $Root "out\electron-builder\win-unpacked"
if (-not (Test-Path (Join-Path $Unpacked "resources\app\dist\backend\backend.exe"))) { Stop-Build "The packaged app has no bundled backend." }
$Installer = Join-Path $Root "out\electron-builder\Astrometrics-Setup-$Version-x64.exe"
if (-not (Test-Path $Installer)) { Stop-Build "electron-builder did not produce $Installer." }

Write-Log "Done. The installer is $Installer"
