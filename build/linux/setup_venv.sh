#!/usr/bin/env bash
set -euo pipefail

# setup_venv.sh
# Creates the Python virtual environment at <repo-root>/.venv with uv and
# installs the Astrometrics package and its dependencies from uv.lock.
#
# Usage:
#   ./build/linux/setup_venv.sh              - create/update .venv then exit
#   ./build/linux/setup_venv.sh --force      - delete existing .venv first then recreate
#
# uv (https://docs.astral.sh/uv/) installs Python 3.15 when the system has
# none, so no PPA or system Python is needed. `uv sync --locked` then installs
# exactly the versions in uv.lock, the same on every machine and in CI.
# The script is idempotent: a second run only brings .venv back in line with
# uv.lock and installs the optional packages again.

ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
VENV_DIR="$ROOT_DIR/.venv"

# The Python that .venv uses. 3.15 is the floor (see requires-python in
# pyproject.toml): the code uses PEP 758 `except A, B:` and the backend
# turns on lazy imports (PEP 810).
PYTHON_VERSION="3.15"

# The uv version installed when uv is missing, read from .tool-versions (the
# one place it is pinned; CI and setup_windows.ps1 read the same file). A newer
# uv already on the machine is used as it is; pyproject.toml sets the lowest
# one ([tool.uv] required-version).
UV_VERSION="$(awk '$1 == "uv" { print $2 }' "$ROOT_DIR/.tool-versions")"
if [ -z "$UV_VERSION" ]; then
  echo "[setup_venv] ERROR: no uv version in .tool-versions" >&2
  exit 1
fi

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

log()  { echo "[setup_venv] $*"; }
err()  { echo "[setup_venv] ERROR: $*" >&2; }
die()  { err "$*"; exit 1; }

# Print the path of uv: on PATH, in its default folder, or freshly installed
# there by uv's own installer.
find_or_install_uv() {
  if command -v uv >/dev/null 2>&1; then
    command -v uv; return 0
  fi
  if [ -x "$HOME/.local/bin/uv" ]; then
    echo "$HOME/.local/bin/uv"; return 0
  fi
  command -v curl >/dev/null 2>&1 || return 1
  log "uv not found; installing uv $UV_VERSION in $HOME/.local/bin ..." >&2
  curl -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh" | sh >&2 || return 1
  [ -x "$HOME/.local/bin/uv" ] || return 1
  echo "$HOME/.local/bin/uv"
}

# ---------------------------------------------------------------------------
# Parse arguments
# ---------------------------------------------------------------------------

FORCE=0
for arg in "$@"; do
  case "$arg" in
    --force|-f) FORCE=1 ;;
    --help|-h)
      cat <<'EOF'
Usage: ./build/linux/setup_venv.sh [OPTIONS]

Creates the Python virtual environment at <repo-root>/.venv with uv and
installs the Astrometrics package with the versions pinned in uv.lock.

Options:
  --force, -f    Delete the existing .venv before recreating it
  --help,  -h    Show this help message
EOF
      exit 0
      ;;
    *)
      die "Unknown argument: $arg"
      ;;
  esac
done

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

log "Repository root: $ROOT_DIR"
cd "$ROOT_DIR"

# Seed the local configuration from the tracked template.
# astrometrics.config.toml holds machine-specific paths and an API key, so
# it is gitignored; without this a fresh clone (and CI) would start with no
# configuration at all.
# The file lives in the user's settings folder, ~/.config/astrometrics. An
# older install may still have one inside the project; that one is used
# as is and no new file is seeded.
CONFIG_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/astrometrics/astrometrics.config.toml"
LEGACY_CONFIG_FILE="$ROOT_DIR/astrometricslib/astrometrics.config.toml"
CONFIG_TEMPLATE="$ROOT_DIR/astrometricslib/astrometrics.config.example.toml"
if [ ! -f "$CONFIG_FILE" ] && [ ! -f "$LEGACY_CONFIG_FILE" ] && [ -f "$CONFIG_TEMPLATE" ]; then
  mkdir -p "$(dirname "$CONFIG_FILE")"
  log "No astrometrics.config.toml found; seeding one from astrometrics.config.example.toml"
  cp "$CONFIG_TEMPLATE" "$CONFIG_FILE"
  log "Edit $CONFIG_FILE to set frames_path and, if using the online solver, api_key"
fi

[ -f "$ROOT_DIR/pyproject.toml" ] || die "pyproject.toml not found in $ROOT_DIR"
[ -f "$ROOT_DIR/uv.lock" ] || die "uv.lock not found in $ROOT_DIR"

UV=$(find_or_install_uv) || die "uv is not installed and could not be installed. Install it (https://docs.astral.sh/uv/getting-started/installation/) and try again."
log "Using $("$UV" --version) at $UV"

# Python from uv's own builds, kept under ~/.local/share/uv/python. System
# updates do not change it, and it carries the headers that pyindi-client and
# the spectrum fit below compile against.
log "Installing Python $PYTHON_VERSION with uv (kept if already installed)..."
"$UV" python install "$PYTHON_VERSION"

# Optionally blow away the existing venv.
if [ "$FORCE" = "1" ] && [ -d "$VENV_DIR" ]; then
  log "--force specified: removing existing $VENV_DIR"
  rm -rf "$VENV_DIR"
fi

# A .venv made by an older version of this script used the system Python
# and could see the system's packages (--system-site-packages). uv writes a
# `uv = <version>` line in pyvenv.cfg; a .venv without it is replaced.
if [ -f "$VENV_DIR/pyvenv.cfg" ] && ! grep -q '^uv = ' "$VENV_DIR/pyvenv.cfg"; then
  log "$VENV_DIR was not made by uv; replacing it."
  rm -rf "$VENV_DIR"
fi

# Install the project in editable mode, with exactly the versions in uv.lock.
# --locked stops with an error when uv.lock no longer matches pyproject.toml;
# after changing a dependency, run `uv lock` and commit uv.lock with it.
# The `mcp` extra adds the MCP SDK, which only the MCP servers in mcp_servers/
# need. The development groups (pyproject.toml [dependency-groups]) add the
# rest: `dev` holds the test tools and the tools the pre-commit hooks run
# (ruff, pyrefly, pre-commit, Vale), `docs` builds the documentation site,
# and `notebooks` runs the example notebooks and Jupyter.
# The `hardware` group is left out here: its packages are installed below, one
# by one, so that one this computer cannot build is only a warning. uv sync
# removes them, so that happens on every run.
log "Installing the project from uv.lock (editable, with the mcp extra and the dev, docs and notebooks groups)..."
"$UV" sync --locked --managed-python --python "$PYTHON_VERSION" \
  --extra mcp --group dev --group docs --group notebooks --no-group hardware \
  || die "uv sync failed. If pyproject.toml changed, run 'uv lock' and try again."

VENV_PYTHON="$VENV_DIR/bin/python"

# Verify the venv python is functional.
"$VENV_PYTHON" -c "import sys; assert sys.prefix != sys.base_prefix, 'Not inside a venv!'" \
  || die "Virtual environment at $VENV_DIR appears broken. Run with --force to recreate it."

# Install packages that uv.lock leaves out into this .venv.
uv_pip_install() { "$UV" pip install --python "$VENV_PYTHON" "$@"; }

# The vale package downloads its program the first time it runs. Run it once
# now, so the documentation-lint hook works later without a network.
log "Fetching the Vale prose linter program..."
"$VENV_DIR/bin/vale" --version >/dev/null 2>&1 || log "WARNING: could not fetch Vale; build/documentation/lint_docs.sh will try again on its first run."

# pyindi-client is the real SWIG binding to the INDI client C++ library.
# Without it, wayfindinglib.drivers.indi.pyindi_compatibility silently
# substitutes a stub whose connectServer() always returns False, so
# telescope control quietly never connects to a real indiserver -- no
# error, just permanent "Disconnected" in the UI. It needs system
# packages (swig, libindi-dev, libcfitsio-dev, libnova-dev, libdbus-1-dev,
# libglib2.0-dev; see .github/actions/setup-python-env/action.yml) that
# aren't guaranteed on every dev machine, so a failed install here is a
# warning, not a fatal error -- the stub keeps everything else working.
log "Installing pyindi-client (real INDI hardware control)..."
uv_pip_install pyindi-client || log "WARNING: pyindi-client install failed; INDI hardware control will use the no-op stub (see wayfindinglib/drivers/indi/pyindi_compatibility.py)."

# CuPy runs photometry's measuring step on an NVIDIA graphics card. It is
# optional: without it (or without a card) photometry measures with NumPy on
# the CPU and gives the same numbers (see
# astrometricslib/pipelines/photometry/pre_processing/gpu_aperture_photometry.py).
# So it is installed only when nvidia-smi finds a card, and a failed install is
# a warning, not an error. The wheel is chosen by the CUDA version the driver
# reports (13 or 12; newer drivers label it "CUDA UMD Version"). The plain
# package is used, not its "ctk" extra: the extra would pull NVIDIA's CUDA
# runtime wheels, which are under NVIDIA's license agreement, and the app asks
# for that agreement only in setup_siril_gpu.sh. CuPy then finds the CUDA
# toolkit already on the machine (for example in /usr/local/cuda), and if there
# is none the app uses the CPU.
# As of 2026-12, CuPy has no wheel for Python 3.15 (its newest are for 3.14), so
# the wheel install fails on 3.15. When the CUDA toolkit's compiler (nvcc) is
# on the machine, the plain cupy package is then built from source against
# that toolkit (about 20 minutes, or less with only the card's own
# architecture). Without nvcc, or if that build fails too, photometry measures
# on the CPU. astrometricslib/_internal/drivers/gpu.py imports CuPy inside
# try/except ImportError, which also keeps that import eager under lazy imports.
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
  CUDA_MAJOR="$(nvidia-smi | sed -nE 's/.*CUDA (UMD )?Version: *([0-9]+)\..*/\2/p' | head -n 1)"
  case "$CUDA_MAJOR" in
    13|12)
      log "NVIDIA card found (CUDA $CUDA_MAJOR). Installing CuPy (GPU photometry)..."
      if ! uv_pip_install "cupy-cuda${CUDA_MAJOR}x"; then
        CUDA_ROOT="${CUDA_PATH:-/usr/local/cuda}"
        if [ -x "$CUDA_ROOT/bin/nvcc" ]; then
          log "No CuPy wheel for this Python. Building CuPy from source with $CUDA_ROOT/bin/nvcc (this takes several minutes)..."
          CUDA_PATH="$CUDA_ROOT" PATH="$CUDA_ROOT/bin:$PATH" \
            CUPY_NVCC_GENERATE_CODE=current CUPY_NUM_BUILD_JOBS="$(nproc)" \
            uv_pip_install --no-binary cupy cupy \
            || log "WARNING: CuPy build from source failed; photometry will measure on the CPU."
        else
          log "WARNING: CuPy install failed and no CUDA toolkit (nvcc) was found to build it; photometry will measure on the CPU."
        fi
      fi
      ;;
    *)
      log "NVIDIA card found, but its driver reports CUDA '${CUDA_MAJOR:-unknown}', not 12 or 13. Skipping CuPy; photometry will measure on the CPU."
      ;;
  esac
else
  log "No NVIDIA card found (nvidia-smi failed). Skipping CuPy; photometry will measure on the CPU."
fi

# nifty-ls speeds up photometry's period search: it finds the periodogram of
# many shuffled light curves in one call on the CPU, and gives the same
# periods, false-alarm probabilities and verdicts as astropy (see
# astrometricslib/pipelines/photometry/processing/periodicity_search.py). It
# is optional: without it the search uses astropy one shuffle at a time. It has
# no Windows wheel, so it is installed here only, and a failed install is a
# warning, not an error. It uses the CPU only, with no GPU extra.
log "Installing nifty-ls (fast period search)..."
uv_pip_install nifty-ls || log "WARNING: nifty-ls install failed; the period search will use astropy (slower)."

# Build the compiled spectrum trail fit (_extractor_c) with the same script
# the Windows setup uses. The spectrum extractor has no Python fallback.
# A module from an older gcc build of this script is removed first, so the
# folder holds only the one this run builds.
EXTRACTOR_DIR="$ROOT_DIR/astrometricslib/pipelines/spectroscopy/pre_processing"
rm -f "$EXTRACTOR_DIR/_extractor_c.so"
log "Building the compiled spectrum fit (_extractor_c)..."
"$VENV_PYTHON" "$ROOT_DIR/build/packaging/build_extractor_c.py" || {
  log "ERROR: compiling _extractor_c.c failed. The spectrum fit needs this module, so gcc must be installed (build-essential)."
  exit 1
}

log "Verifying package installation..."
"$VENV_PYTHON" - <<'EOF'
import sys
try:
    import astrometricslib
    import wayfindinglib
    print(f"  ✓ astrometricslib {astrometricslib.__version__}")
    print(f"  ✓ wayfindinglib {wayfindinglib.__version__}")
except Exception as e:
    print(f"  ✗ Verification failed: {e}", file=sys.stderr)
    sys.exit(1)
EOF

log ""
log "Setup complete. Virtual environment is ready at:"
log "  $VENV_DIR"
log ""
log "To activate manually:"
log "  source $VENV_DIR/bin/activate"
