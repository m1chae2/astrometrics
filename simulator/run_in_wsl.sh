#!/usr/bin/env bash
# run_in_wsl.sh
# Runs the simulator in WSL for the Windows app. `simulator.windows_launch`
# starts it from the repository folder and passes its options on to
# `simulator.launch`.
#
# It runs until its input closes. Windows closes the input when the app ends,
# also when the app is ended by force, so no simulator is left behind.
#
# Exit code: the launcher's (75 means "the user chose the real telescope"), or
# 78 when the setup is missing or older than the app.
set -uo pipefail

VENV="${ASTROMETRICS_WSL_VENV:-$HOME/.local/share/astrometrics-wsl/venv}"
LOG_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/astrometrics/logs/run"

if [ ! -x "$VENV/bin/python" ]; then
  echo "The simulator is not set up in WSL. Run build\\windows\\setup_simulator.ps1." >&2
  exit 78
fi
if ! sha256sum --check --status "$VENV/../uv.lock.sha256" 2>/dev/null; then
  echo "The app's Python packages changed. Run build\\windows\\setup_simulator.ps1 again." >&2
  exit 78
fi

# KStars and PHD2 need the user's session bus, which starts shortly after WSL.
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
for _ in $(seq 1 "${ASTROMETRICS_WSL_BUS_WAIT:-60}"); do
  [ -S "$XDG_RUNTIME_DIR/bus" ] && break
  sleep 0.5
done
# WSL can show Linux windows on the Windows desktop. The simulator's stay hidden.
unset DISPLAY WAYLAND_DISPLAY

export PYTHONPATH="$PWD" PYTHONFAULTHANDLER=1
# Compiled Python files stay out of the Windows folder, where they are slow.
export PYTHONPYCACHEPREFIX="$HOME/.cache/astrometrics-wsl/pycache"
mkdir -p "$LOG_DIR"

# When Windows ends WSL's side of the link, this script must live long enough
# to stop the simulator, and the simulator must be able to go on writing: tee
# keeps the log file when Windows no longer reads.
trap '' HUP PIPE
exec 3<&0
"$VENV/bin/python" -u -m simulator.launch --hand-back "$@" </dev/null 3<&- \
  > >(tee --output-error=warn-nopipe "$LOG_DIR/simulator.log") 2>&1 &
launcher=$!
trap 'kill -TERM "$launcher" 2>/dev/null' TERM INT

(
  trap - TERM
  while read -r -u 3 _; do :; done
  kill -TERM "$launcher" 2>/dev/null
) >/dev/null 2>&1 &
watcher=$!
exec 3<&-

# A trapped signal ends `wait` early, so wait until the launcher is gone.
wait "$launcher"
status=$?
while kill -0 "$launcher" 2>/dev/null; do
  wait "$launcher"
  status=$?
done
kill "$watcher" 2>/dev/null
exit "$status"
