#!/usr/bin/env bash
# build_astrometrics.sh
# Builds the Astrometrics desktop app for Linux and packages it as a .deb.
#
# The package carries everything the app needs to run: the Electron window,
# the built UI, and the Python backend bundled by PyInstaller as one program
# (dist/backend/backend). The Python packages come from uv.lock, so a
# release can be rebuilt with exactly the same versions. Installing the .deb
# runs no Python or pip on the user's computer.
#
# Usage:
#   ./build/linux/build_astrometrics.sh                  - build for x64
#   ./build/linux/build_astrometrics.sh --arch arm64     - build for another architecture
#   ./build/linux/build_astrometrics.sh --skip-backend   - reuse an existing dist/backend
#
# The .deb is written to out/make/deb/<arch>/. build/linux/verify_deb.sh
# checks its contents.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

ARCH="x64"
SKIP_BACKEND=0
usage() { echo "Usage: $0 [--arch x64|arm64|armv7l] [--skip-backend]"; }
while [[ $# -gt 0 ]]; do
  case "$1" in
    --arch) ARCH="$2"; shift 2 ;;
    --arch=*) ARCH="${1#*=}"; shift ;;
    --skip-backend) SKIP_BACKEND=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 1 ;;
  esac
done

log() { echo "[build_astrometrics] $*"; }
die() { echo "[build_astrometrics] ERROR: $*" >&2; exit 1; }

BACKEND_EXE="dist/backend/backend"

# 1. Prerequisites.
log "[1/7] Checking prerequisites..."
command -v node >/dev/null 2>&1 || die "Node.js not found. Install Node.js 26."
command -v dpkg-deb >/dev/null 2>&1 || die "dpkg-deb not found. The .deb build needs Debian or Ubuntu."
command -v fakeroot >/dev/null 2>&1 || die "fakeroot not found. Install it with: sudo apt-get install fakeroot"
[ -f uv.lock ] || die "uv.lock not found in $ROOT_DIR."

# 2. Node packages, exactly as in package-lock.json.
log "[2/7] Installing Node packages..."
npm ci --no-audit --no-fund

# 3. Aladin Lite, the sky viewer the app loads from its own files.
log "[3/7] Fetching Aladin Lite..."
bash build/packaging/fetch_aladin.sh

# 4. The UI. Vite writes it to dist/ and empties that folder first, so this
#    runs before the backend build, which also writes to dist/.
log "[4/7] Building the UI (Vite)..."
npm run build

# 5. The Python backend as one program, from the packages in uv.lock.
#    setup_venv.sh installs uv and Python 3.15 when they are missing.
#    PyInstaller comes with the dev group.
if [ "$SKIP_BACKEND" -eq 1 ]; then
  log "[5/7] Skipping the backend build (--skip-backend)."
  [ -x "$BACKEND_EXE" ] || die "--skip-backend was given, but $BACKEND_EXE does not exist."
else
  log "[5/7] Building the backend (PyInstaller)..."
  ./build/linux/setup_venv.sh
  .venv/bin/pyinstaller backend/backend.spec --noconfirm --clean
  [ -x "$BACKEND_EXE" ] || die "PyInstaller did not produce $BACKEND_EXE."
fi

# 6. Start the bundled backend once and wait for it to answer, so a
#    program that cannot start is caught here and not on a user's computer.
log "[6/7] Checking that the bundled backend starts..."
CHECK_PORT=5005
ASTROMETRICS_PORT="$CHECK_PORT" "$BACKEND_EXE" &
BACKEND_PID=$!
STARTED=0
for _ in $(seq 1 60); do
  if curl -s "http://127.0.0.1:$CHECK_PORT/" >/dev/null; then
    STARTED=1
    break
  fi
  kill -0 "$BACKEND_PID" 2>/dev/null || break
  sleep 1
done
kill "$BACKEND_PID" 2>/dev/null || true
wait "$BACKEND_PID" 2>/dev/null || true
[ "$STARTED" -eq 1 ] || die "The bundled backend did not answer on port $CHECK_PORT within 60 s."
log "The bundled backend answered."

# 6b. Run the bundle check: the spectrum packages (specutils, asdf,
#     dust_extinction) import and work inside the bundle. The backend loads
#     them lazily, so starting it does not prove this.
log "Checking that the spectrum packages work in the bundle..."
"$(dirname "$BACKEND_EXE")/bundle_check" || die "The bundle check failed: specutils or dust_extinction does not work inside the bundle."

# 7. The .deb, made by Electron Forge (see forge.config.js).
log "[7/7] Making the .deb (Electron Forge, arch=$ARCH)..."
npx electron-forge make --platform=linux --arch="$ARCH"

log "Done. The .deb is in $ROOT_DIR/out/make/deb/$ARCH/"
