#!/usr/bin/env bash
set -euo pipefail

# setup_offline_catalogs.sh
# Sets up the offline star catalogs the pipelines read before asking the internet: the Skiff
# catalog of MK spectral types (97 MB), the IAU list of star names (70 kB), the AAVSO variable star
# index VSX (about 1 GB) and lists of galaxies, nebulae and bright stars (about 70 MB). The files go in ~/.cache/astrometrics/catalogs. A file that is
# already there and good is kept; a download that fails its checks is deleted.
# The work is done by astrometricslib/scripts/set_up_offline_catalogs.py; the sources and checks
# are in astrometricslib/_internal/drivers/local_catalogs/catalog_files.py.
#
# The local Gaia star catalog (all stars to G = 18, about 65 GB read and 11 GB kept) is apart,
# because it takes hours: --gaia runs astrometricslib/scripts/set_up_gaia_catalog.py instead.
# Its download needs pyarrow, which must never be in the app's .venv (with lazy imports on, pandas
# then fails to import and the app does not start). So uv runs the download in a temporary
# environment of its own. --check needs no pyarrow and runs from .venv.
#
# Usage:
#   ./build/linux/setup_offline_catalogs.sh --check           - report the state of each file; change nothing
#   ./build/linux/setup_offline_catalogs.sh                   - download what is missing
#   ./build/linux/setup_offline_catalogs.sh --force --only vsx - download the chosen file again
#   ./build/linux/setup_offline_catalogs.sh --gaia            - download the Gaia catalog, or go on
#   ./build/linux/setup_offline_catalogs.sh --gaia --check    - report its size and state
#
# Run it as your own user, not with sudo: everything it changes is in your home folder.

ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"

err()  { echo "[setup_offline_catalogs] ERROR: $*" >&2; }
die()  { err "$*"; exit 1; }

if [ "$(id -u)" = "0" ]; then
  die "Run this as your own user, not with sudo. It changes only files in your home folder."
fi

PYTHON="$ROOT_DIR/.venv/bin/python"
[ -x "$PYTHON" ] || die "No virtual environment found. Run ./build/linux/setup_venv.sh first."

cd "$ROOT_DIR"

# The one place this version is written for the shell; the Python script names the same one.
PYARROW="pyarrow==27.0.0"

if [ "${1:-}" != "--gaia" ]; then
  exec env PYTHONPATH="$ROOT_DIR" "$PYTHON" -m astrometricslib.scripts.set_up_offline_catalogs "$@"
fi
shift
for argument in "$@"; do
  if [ "$argument" = "--check" ]; then
    exec env PYTHONPATH="$ROOT_DIR" "$PYTHON" -m astrometricslib.scripts.set_up_gaia_catalog "$@"
  fi
done

UV="$(command -v uv || true)"
[ -n "$UV" ] || UV="$HOME/.local/bin/uv"
[ -x "$UV" ] || die "uv not found. Run ./build/linux/setup_venv.sh first."
# --isolated: a temporary environment, so .venv is not touched. --frozen: uv.lock is not changed.
exec env PYTHONPATH="$ROOT_DIR" "$UV" run --isolated --frozen --no-default-groups --python "$PYTHON" \
  --with "$PYARROW" python -m astrometricslib.scripts.set_up_gaia_catalog "$@"
