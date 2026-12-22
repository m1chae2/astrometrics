#!/bin/bash
# Run a real-data script against COPIES of the library only. Usage:
#   realrun.sh <checkout> <script.py> [args...]
#
# The script must be a .py file inside ASTROMETRICS_SCRATCH and should have an
# `if __name__ == "__main__":` guard (the frame job's worker processes need it). It runs with
# ASTROMETRICS_CONFIG_PATH set to ASTROMETRICS_COPY_CONFIG and PYTHONPATH set to the checkout, in
# a heavy-work slot. The run is refused when the copy config's library or stacks folder lies
# outside ASTROMETRICS_SCRATCH, or when the copy databases store absolute paths outside it (other
# than frames under frames_path; stack files there are refused), so a mistaken copy cannot reach
# the real library.
#
# The copy library lists the REAL frame files, and stacking's set-aside step moves cloudy or
# trailed frames into an `_excluded` folder beside them. So the script never reads the copy config
# itself: it reads a derived file (<copy config>.realrun.toml) in which
# `set_aside_bad_frames_enabled` is forced to "false", whatever the copy config says.
#
# A run that starts Siril can change the user's real Siril settings: Siril keeps them under
# XDG_DATA_HOME and saves them when it ends. Set XDG_DATA_HOME to a folder inside
# ASTROMETRICS_SCRATCH for such a run. Keep the copy out of /tmp too, because the Flatpak build of
# Siril cannot see the files there.
#
# Required environment variables:
#   ASTROMETRICS_SCRATCH       the folder that holds the copies and the scripts
#   ASTROMETRICS_COPY_CONFIG   the copy's config file, inside ASTROMETRICS_SCRATCH
source "$(dirname "${BASH_SOURCE[0]}")/common.sh" "$1" || exit 2
: "${ASTROMETRICS_SCRATCH:?set ASTROMETRICS_SCRATCH to the folder that holds the copies}"
: "${ASTROMETRICS_COPY_CONFIG:?set ASTROMETRICS_COPY_CONFIG to the copy config file}"
SCRATCH="$(realpath "$ASTROMETRICS_SCRATCH")"
CONFIG="$(realpath "$ASTROMETRICS_COPY_CONFIG")"
script="$(realpath "$2")"
shift 2

case "$script" in "$SCRATCH"/*.py) ;; *) echo "the script must be a .py file in $SCRATCH" >&2; exit 2 ;; esac
case "$CONFIG" in "$SCRATCH"/*) ;; *) echo "the copy config must be in $SCRATCH" >&2; exit 2 ;; esac
for key in path stacks_path; do
  value=$(grep -m1 "^$key = " "$CONFIG" | cut -d'"' -f2)
  case "$value" in "$SCRATCH"/*) ;; *) echo "the copy config's $key is not in $SCRATCH: $value" >&2; exit 2 ;; esac
done

# The copy database must not store paths to the real stacks or data folders (frames may stay).
ASTROMETRICS_SCRATCH="$SCRATCH" "$PY/python" "$TOOLS/copy_path_guard.py" check "$CONFIG" || exit 2

# Derive the config the run reads, with the set-aside step forced off (see the header). The awk
# program (set_aside_off.awk) replaces the key inside [Processing.Siril], or adds it after that header; it adds the
# section when the config has none.
RUN_CONFIG="${CONFIG%.toml}.realrun.toml"
awk -f "$TOOLS/set_aside_off.awk" "$CONFIG" > "$RUN_CONFIG" || exit 2
grep -q '^set_aside_bad_frames_enabled = "false"$' "$RUN_CONFIG" || { echo "could not turn the set-aside step off in $RUN_CONFIG" >&2; exit 2; }

ASTROMETRICS_CONFIG_PATH="$RUN_CONFIG" PYTHONPATH="$WT" heavy "$PY/python" "$script" "$@"
