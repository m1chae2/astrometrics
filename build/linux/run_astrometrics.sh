#!/usr/bin/env bash
set -euo pipefail

# run_astrometrics.sh (moved to scripts/)
# Wraps the Astrometrics backend + frontend/electron startup.
#
# The backend is launched first, in the background, WITHOUT waiting for it to
# answer, and Electron is started as soon as Vite is up. That way the splash
# screen appears within a couple of seconds and stays up while the backend
# starts and loads its star catalog (Electron polls the backend's /api/ready
# route before opening the main window). Running run_backend.sh start first
# would defeat that: it blocks until the backend answers, so Electron -- and
# its splash -- could not start until the wait was already over.
#
# A backend that is already running is left alone. `stop` and `restart` also
# stop the backend; `foreground` stops it on exit only if it launched it.
# Set DEV_LAN=1 to bind the backend to the LAN too, matching Vite.
#
# `start` with Electron already running does not restart it: it passes
# --mode, an astrometrics:// link or a file to the open window, which switches
# in place. `restart` does a full stop and start. `foreground` (the desktop
# icon) does the same, and both do nothing while another start is in progress,
# so a second click never stops the first one.
#
# Usage:
#   ./run_astrometrics.sh start [port]        - Start in background
#   ./run_astrometrics.sh stop                - Stop background processes
#   ./run_astrometrics.sh restart [port]      - Restart background processes
#   ./run_astrometrics.sh status              - Show status
#   ./run_astrometrics.sh foreground [port]   - Run in foreground (original behavior)
#   ./run_astrometrics.sh [port]              - Defaults to foreground

ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
# Console output goes to the user's log folder, not the project folder.
LOG_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/astrometrics/logs/run"
PID_DIR="$ROOT_DIR/.run_pids"
mkdir -p "$LOG_DIR" "$PID_DIR"

VITE_PID_FILE="$PID_DIR/vite.pid"
ELECTRON_PID_FILE="$PID_DIR/electron.pid"
BACKEND_PID_FILE="$PID_DIR/backend.pid"
# Held (flock) from the first check until Electron runs; see begin_start.
START_LOCK_FILE="$PID_DIR/start.lock"
BACKEND_LAUNCHER="$ROOT_DIR/build/linux/run_backend.sh"
BACKEND_URL="http://127.0.0.1:5000/"
# Set to 1 when this invocation launched the backend, so `foreground` knows
# whether it is responsible for stopping it on exit.
BACKEND_LAUNCHED_HERE=0

# Default values
CMD="foreground"
PORT=5173
OPEN_FILE=""
OPEN_URL=""
APP_MODE=""
# Electron's own remote-debugging port (fixed, unrelated to Vite's $PORT).
# stop_frontend force-frees this too, since a previous Electron instance
# that hasn't fully exited yet holding it is what causes a fresh launch to
# fail with "bind() failed: Address already in use".
ELECTRON_DEBUG_PORT=9222

# Parse arguments
while [ $# -gt 0 ]; do
    case "$1" in
        start|stop|restart|status|foreground)
            CMD="$1"
            shift
            if [ $# -gt 0 ] && [[ "$1" =~ ^[0-9]+$ ]]; then
                PORT="$1"
                shift
            fi
            ;;
        --mode=*)
            APP_MODE="${1#*=}"
            shift
            ;;
        --mode)
            shift
            if [ $# -gt 0 ]; then
                APP_MODE="$1"
                shift
            fi
            ;;
        --lan)
            export DEV_LAN=1
            shift
            ;;
        astrometrics://*)
            OPEN_URL="$1"
            shift
            ;;
        *)
            if [[ "$1" =~ ^[0-9]+$ ]]; then
                PORT="$1"
            else
                OPEN_FILE="$(realpath "$1" 2>/dev/null || echo "$1")"
            fi
            shift
            ;;
    esac
done

# Detect IP logic
detect_lan_ip() {
  if command -v ip >/dev/null 2>&1; then
    out=$(ip route get 1.1.1.1 2>/dev/null || true)
    if [ -n "$out" ]; then
      src=$(echo "$out" | sed -n 's/.* src \([0-9.]*\).*/\1/p') || true
      if [ -n "$src" ] && [ "$src" != "127.0.0.1" ]; then
        echo "$src"; return 0
      fi
    fi
  fi
  if command -v hostname >/dev/null 2>&1; then
    ips=$(hostname -I 2>/dev/null || true)
    for ipaddr in $ips; do
      case "$ipaddr" in 127.*|::1) continue ;; esac
      echo "$ipaddr"; return 0
    done
  fi
  if command -v ip >/dev/null 2>&1; then
    ip -4 addr | awk '/inet / { sub(/\/.*$/, "", $2); if ($2 != "127.0.0.1") { print $2; exit } }'
    return 0
  fi
  echo "127.0.0.1"
}

if [ -n "${DEV_HOST:-}" ]; then
  HOST=${DEV_HOST}
elif [ "${DEV_LAN:-0}" = "1" ]; then
  HOST=$(detect_lan_ip)
else
  HOST=127.0.0.1
fi
VITE_URL="http://${HOST}:${PORT}"
if [ -n "$APP_MODE" ]; then
  encoded_mode=$(echo "$APP_MODE" | sed 's/ /%20/g')
  VITE_URL="${VITE_URL}/?mode=${encoded_mode}"
fi

# Force-frees whatever is bound to a port, regardless of whether we have a
# PID file for it. Defaults to $PORT (Vite) when called with no argument,
# matching every call site that existed before this took a parameter.
kill_port_pids() {
  local port="${1:-$PORT}"
  local pids
  pids=""
  if command -v ss >/dev/null 2>&1; then
    pids=$(ss -ltnp "sport = :${port}" 2>/dev/null | grep -o 'pid=[0-9]*' | sed 's/pid=//' | tr '\n' ' ') || true
  elif command -v lsof >/dev/null 2>&1; then
    pids=$(lsof -ti :"${port}" 2>/dev/null | tr '\n' ' ') || true
  elif command -v netstat >/dev/null 2>&1; then
    pids=$(netstat -ltnp 2>/dev/null | grep ":${port} " | grep -o 'pid=[0-9]*' | sed 's/pid=//' | tr '\n' ' ') || true
  fi

  if [ -n "$pids" ]; then
    echo "Killing PIDs using ${port}: $pids"
    for p in $pids; do
      [ -n "$p" ] && kill -9 "$p" 2>/dev/null || true
    done
  fi
}

# ---------------------------------------------------------------------------
# wait_for_pid_exit: polls until a PID is no longer running, or
# max_wait_seconds elapses. Used so stop_frontend only reports a process
# stopped once it actually has, instead of guessing with a fixed sleep --
# restarting immediately after only sending a kill signal can otherwise
# race a fresh launch against a previous instance that hasn't fully torn
# down yet (e.g. Electron's fixed remote-debugging port failing to bind
# because the old instance still held it).
# ---------------------------------------------------------------------------
wait_for_pid_exit() {
  local pid="$1"
  local max_wait_seconds="${2:-5}"
  local max_ticks=$((max_wait_seconds * 2))
  local ticks=0
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$ticks" -ge "$max_ticks" ]; then
      return 1
    fi
    sleep 0.5
    ticks=$((ticks + 1))
  done
  return 0
}

# ---------------------------------------------------------------------------
# check_and_fix_sandbox: checks whether chrome-sandbox has root setuid
# permissions. If non-interactive sudo succeeds, it fixes permissions;
# otherwise it safely sets FORCE_NO_SANDBOX=1 without blocking or prompting.
# Since Electron 42, `npm install` no longer downloads the Electron binary;
# it is fetched on first launch. Fetch it here first, so chrome-sandbox
# exists to be checked before that first launch.
# ---------------------------------------------------------------------------
check_and_fix_sandbox() {
  local cs_path="$ROOT_DIR/node_modules/electron/dist/chrome-sandbox"
  if [ ! -f "$cs_path" ] && [ -f "$ROOT_DIR/node_modules/electron/install.js" ]; then
    echo "Downloading the Electron binary..."
    (cd "$ROOT_DIR" && node node_modules/electron/install.js) || true
  fi
  [ ! -f "$cs_path" ] && return 0
  owner=$(stat -c '%u' "$cs_path" 2>/dev/null || echo "")
  mode=$(stat -c '%a' "$cs_path" 2>/dev/null || echo "")
  if [ "$owner" = "0" ] && [ "$mode" = "4755" ]; then return 0; fi
  if sudo -n chown root:root "$cs_path" 2>/dev/null && sudo -n chmod 4755 "$cs_path" 2>/dev/null; then
    return 0
  else
    FORCE_NO_SANDBOX=1
    return 1
  fi
}

# ---------------------------------------------------------------------------
# check_frontend_deps: verifies that vite is available or runs npm ci.
# ---------------------------------------------------------------------------
check_frontend_deps() {
  if [ -x "$ROOT_DIR/node_modules/.bin/vite" ]; then return 0; fi
  if command -v npm >/dev/null 2>&1; then
    echo "Installing frontend dependencies..."
    (cd "$ROOT_DIR" && npm ci) || return 1
    return 0
  fi
  echo "npm not found."
  return 1
}

# ---------------------------------------------------------------------------
# ensure_prerequisites: runs frontend dependency and sandbox checks prior
# to starting the application services.
# ---------------------------------------------------------------------------
ensure_prerequisites() {
  check_frontend_deps || exit 1
  check_and_fix_sandbox || true
}

# --- Background execution functions ---

# Waits while run_backend.sh is stopping a backend (its backend.stopping
# marker), so a launch right after closing the app does not mistake the
# backend that is shutting down for one that is running. A marker older than
# 90 s is left over from a stop that was killed, and is ignored (a stop takes
# at most a little over 60 s, see STOP_WAIT_POLLS in run_backend.sh).
wait_for_backend_stop() {
  local marker="$PID_DIR/backend.stopping"
  local waited=0
  while [ -f "$marker" ] && [ "$waited" -lt 90 ]; do
    if [ $(( $(date +%s) - $(stat -c %Y "$marker" 2>/dev/null || date +%s) )) -gt 90 ]; then
      break
    fi
    [ "$waited" -eq 0 ] && echo "Waiting for the previous backend to finish stopping..."
    sleep 1
    waited=$((waited + 1))
  done
}

backend_is_running() {
  wait_for_backend_stop
  if [ -f "$BACKEND_PID_FILE" ] && kill -0 "$(cat "$BACKEND_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  curl -s -o /dev/null --max-time 3 "$BACKEND_URL"
}

# Launches the backend and returns immediately (it keeps starting up in the
# background). Leaves an already-running backend alone.
launch_backend_bg() {
  if backend_is_running; then
    echo "Backend already running; not starting another."
    return 0
  fi
  local launcher_args=()
  [ "${DEV_LAN:-0}" = "1" ] && launcher_args+=(--lan)
  echo "Launching backend (logs: $LOG_DIR/backend.log)..."
  # Explicit `|| return 1`: callers use this inside `if !`, where `set -e` is
  # suppressed, so a failed launch would otherwise be silently ignored.
  "$BACKEND_LAUNCHER" ${launcher_args[@]+"${launcher_args[@]}"} launch 9>&- || return 1
  BACKEND_LAUNCHED_HERE=1
}

# Stops the backend whenever explicit stop/restart is requested.
stop_backend() {
  "$BACKEND_LAUNCHER" stop
}

# Stops the backend only if this invocation launched it, so exiting or failing
# never takes down a backend the user started separately.
stop_backend_if_launched_here() {
  if [ "$BACKEND_LAUNCHED_HERE" = "1" ]; then
    stop_backend
  fi
}

# Name of the systemd group (slice) that holds the backend, Vite and Electron.
# `systemd-cgls --user-unit astrometrics.slice` shows them as one tree, and
# `systemctl --user stop astrometrics.slice` stops all of them.
ASTROMETRICS_SLICE="astrometrics.slice"

# Sets ASTROMETRICS_SLICE_PREFIX (an array) to the words that run a command in
# its own scope inside the slice. The array is empty when there is no systemd
# user session, and the command then starts as before.
# Argument: a short name for the unit (vite, electron).
astrometrics_slice_prefix() {
  ASTROMETRICS_SLICE_PREFIX=()
  if command -v systemd-run >/dev/null 2>&1 \
      && systemd-run --user --scope --quiet true >/dev/null 2>&1; then
    # systemd-run replaces itself with the command, so $! is still the command's pid.
    ASTROMETRICS_SLICE_PREFIX=(systemd-run --user --scope --quiet "--slice=$ASTROMETRICS_SLICE" "--unit=astrometrics-$1-$(date +%Y%m%d%H%M%S).scope")
  fi
}

# Stops everything left in the slice (called after the normal, graceful stops).
stop_slice() {
  if command -v systemctl >/dev/null 2>&1 \
      && systemctl --user is-active --quiet "$ASTROMETRICS_SLICE" 2>/dev/null; then
    echo "Stopping what is left in $ASTROMETRICS_SLICE..."
    systemctl --user stop "$ASTROMETRICS_SLICE" 2>/dev/null || true
  fi
}

start_vite_bg() {
  echo "Starting Vite on ${PORT} (logs: $LOG_DIR/vite.log)..."
  local host_arg=""
  [ "${DEV_LAN:-0}" = "1" ] && host_arg="--host 0.0.0.0"
  astrometrics_slice_prefix vite
  (cd "$ROOT_DIR" && exec ${ASTROMETRICS_SLICE_PREFIX[@]+"${ASTROMETRICS_SLICE_PREFIX[@]}"} npm run dev -- --port "$PORT" $host_arg) >"$LOG_DIR/vite.log" 2>&1 9>&- &
  echo $! > "$VITE_PID_FILE"
}

# ---------------------------------------------------------------------------
# start_electron_bg: launches Electron against the active Vite URL.
# If WATCH=1 is set, runs Electron under Node's built-in watch mode
# (node --watch-path), which restarts it whenever a file under electron/
# (main process, preload) changes. Otherwise launches Electron directly so
# that window closure triggers immediate application shutdown.
# ---------------------------------------------------------------------------
start_electron_bg() {
    local extra_args="--ozone-platform-hint=auto --enable-features=WaylandWindowDecorations"
    [ "${FORCE_NO_SANDBOX:-0}" = "1" ] && extra_args+=" --no-sandbox"
    # Pick the graphics card BEFORE Electron starts (it cannot switch cards while it runs).
    # electron/gpu_choice.js reads ASTROMETRICS_GPU or the "gpu" key in [Frontend] of the settings file
    # (never writes it). "auto" = NVIDIA on AC power, Intel on battery. It sets the card variables and the switches.
    local ELECTRON_GPU_SWITCHES="" ELECTRON_GPU_REASON=""
    if command -v node >/dev/null 2>&1; then
        eval "$(cd "$ROOT_DIR" && node electron/gpu_choice.js shell-plan 2>/dev/null)" || true
        [ -n "$ELECTRON_GPU_REASON" ] && echo "Graphics card: ${ELECTRON_GPU_REASON}"
        extra_args+=" ${ELECTRON_GPU_SWITCHES}"
    fi
    local file_arg=""
    [ -n "${OPEN_FILE:-}" ] && file_arg="\"${OPEN_FILE}\""

    cd "$ROOT_DIR" || return 1
    astrometrics_slice_prefix electron
    # The local launcher directly: `npx` adds about 0.25 s of its own start-up.
    if [ -x node_modules/.bin/electron ]; then
        set +e
        if [ "${WATCH:-0}" = "1" ]; then
            echo "Starting Electron (watch mode) (logs: $LOG_DIR/electron.log)..."
            # OPEN_FILE is passed as one argument, so a path with spaces stays whole.
            ELECTRON_RENDERER_URL="${VITE_URL}" SKIP_BACKEND=1 NODE_ENV=development ${ASTROMETRICS_SLICE_PREFIX[@]+"${ASTROMETRICS_SLICE_PREFIX[@]}"} node --watch-path=electron --watch-preserve-output node_modules/electron/cli.js . --remote-debugging-port=${ELECTRON_DEBUG_PORT} ${extra_args} ${OPEN_FILE:+"$OPEN_FILE"} >"$LOG_DIR/electron.log" 2>&1 9>&- &
        else
            echo "Starting Electron (logs: $LOG_DIR/electron.log)..."
            ELECTRON_RENDERER_URL="${VITE_URL}" SKIP_BACKEND=1 NODE_ENV=development ${ASTROMETRICS_SLICE_PREFIX[@]+"${ASTROMETRICS_SLICE_PREFIX[@]}"} node_modules/.bin/electron . --remote-debugging-port=${ELECTRON_DEBUG_PORT} ${extra_args} ${file_arg} >"$LOG_DIR/electron.log" 2>&1 9>&- &
        fi
        local pid=$!
        set -e
        echo "$pid" > "$ELECTRON_PID_FILE"
    else
        echo "node_modules/.bin/electron not found; run npm ci." >&2
    fi
}

# ---------------------------------------------------------------------------
# electron_is_running: true when Electron is already running for this app.
# Same check as status_check: the PID file first, then Electron's own program.
# ---------------------------------------------------------------------------
electron_is_running() {
  if [ -f "$ELECTRON_PID_FILE" ] && kill -0 "$(cat "$ELECTRON_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  pgrep -f "node_modules/electron/dist/electron --remote-debugging-port" >/dev/null 2>&1
}

# ---------------------------------------------------------------------------
# hand_over_to_running_electron: starts Electron once more with the display,
# link or file. Electron's single-instance lock passes them to the open window
# (electron/main.js, "second-instance"), which switches in place, and this
# extra process exits at once. A time limit stops it if the lock was not held,
# so it cannot stay behind as a second app.
# ---------------------------------------------------------------------------
hand_over_to_running_electron() {
  local args=()
  [ -n "$APP_MODE" ] && args+=("--mode=$APP_MODE")
  [ -n "$OPEN_URL" ] && args+=("$OPEN_URL")
  [ -n "$OPEN_FILE" ] && args+=("$OPEN_FILE")
  echo "Astrometrics is already running; switching the open window."
  local status=0
  (cd "$ROOT_DIR" && SKIP_BACKEND=1 NODE_ENV=development exec timeout --kill-after=3 15 \
    node_modules/.bin/electron . ${args[@]+"${args[@]}"}) >>"$LOG_DIR/electron-handover.log" 2>&1 || status=$?
  if [ "$status" -eq 124 ] || [ "$status" -eq 137 ]; then
    echo "The extra Electron did not exit; stopped it. Use restart if the app is not responding." >&2
    return 1
  fi
}

# ---------------------------------------------------------------------------
# begin_start: decides whether this run may start the app. Exits when another
# start is in progress, or when the app runs (its window gets the request).
# Otherwise it holds the start lock on file descriptor 9 until end_start, or
# until this script ends. The programs started in between close descriptor 9,
# so that they do not keep the lock.
# ---------------------------------------------------------------------------
begin_start() {
  exec 9>"$START_LOCK_FILE"
  if command -v flock >/dev/null 2>&1 && ! flock -n 9; then
    echo "Astrometrics is already starting; nothing to do."
    exit 0
  fi
  if electron_is_running; then
    local status=0
    hand_over_to_running_electron 9>&- || status=$?
    exit "$status"
  fi
}

end_start() {
  exec 9>&-
}

wait_for_vite() {
  echo "Waiting for Vite..."
  local tries=0
  local max=60
  while [ $tries -lt $max ]; do
    if curl -sSf --connect-timeout 1 "http://${HOST}:${PORT}/" >/dev/null 2>&1; then return 0; fi
    sleep 0.5
    tries=$((tries+1))
  done
  echo "Vite timeout."
  tail -n 20 "$LOG_DIR/vite.log"
  return 1
}

stop_frontend() {
  echo "Stopping Astrometrics frontend processes..."
  if [ -f "$ELECTRON_PID_FILE" ]; then
    epid=$(cat "$ELECTRON_PID_FILE" 2>/dev/null || true)
    if [ -n "$epid" ]; then
      echo "Stopping Electron (pid $epid)..."
      kill "$epid" 2>/dev/null || true
      # A heavy Electron app (GPU process, tray, possibly several windows
      # each running their own shutdown cleanup) can take longer than a
      # token sleep to actually exit -- wait for real, then escalate.
      if ! wait_for_pid_exit "$epid" 5; then
        echo "Electron did not exit in time; sending SIGKILL..."
        kill -9 "$epid" 2>/dev/null || true
        wait_for_pid_exit "$epid" 3 || true
      fi
      rm -f "$ELECTRON_PID_FILE"
    fi
  fi
  if [ -f "$VITE_PID_FILE" ]; then
    vpid=$(cat "$VITE_PID_FILE" 2>/dev/null || true)
    if [ -n "$vpid" ]; then
      echo "Stopping Vite (pid $vpid)..."
      kill "$vpid" 2>/dev/null || true
      wait_for_pid_exit "$vpid" 3 || true
      rm -f "$VITE_PID_FILE"
    fi
  fi
  # Force-free both ports regardless of whether the PID waits above
  # succeeded -- catches orphaned processes never tracked by a PID file,
  # and anything that still didn't release its port in time. Electron's
  # debug port matters here too: a fresh launch failing to bind it (because
  # the previous instance still held it) is what caused the original
  # "partially started" bug this function is now guarding against.
  kill_port_pids "$PORT"
  kill_port_pids "$ELECTRON_DEBUG_PORT"
}

stop_all() {
  stop_frontend
  stop_backend
  # Anything the graceful stops missed (a stray helper, a hung child) is still
  # in the slice, so it cannot outlive `stop`.
  stop_slice
}

stop_what_this_run_started() {
  # Say so before the ports are freed: a start in the next second must wait for
  # this stop, not take the backend for a running one and lose its Vite to it.
  [ "$BACKEND_LAUNCHED_HERE" = "1" ] && touch "$PID_DIR/backend.stopping"
  stop_frontend
  stop_backend_if_launched_here
}

status_check() {
  local running=0
  local epid=""
  if [ -f "$ELECTRON_PID_FILE" ] && kill -0 "$(cat "$ELECTRON_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    epid="$(cat "$ELECTRON_PID_FILE")"
  else
    # Match Electron's own program only, for the same reason as Vite below.
    epid=$(pgrep -f "node_modules/electron/dist/electron --remote-debugging-port" | head -n 1 || true)
  fi

  if [ -n "$epid" ] && kill -0 "$epid" 2>/dev/null; then
    echo "Electron is running (pid $epid)."
    running=1
  else
    echo "Electron is NOT running."
  fi

  local vpid=""
  if [ -f "$VITE_PID_FILE" ] && kill -0 "$(cat "$VITE_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    vpid="$(cat "$VITE_PID_FILE")"
  else
    # Match Vite's own command line only. A bare "vite" also matched any
    # shell whose command text mentioned it, so status reported Vite as
    # running after it had stopped.
    vpid=$(pgrep -f "node_modules/.bin/vite --port ${PORT}" | head -n 1 || true)
  fi

  if [ -n "$vpid" ] || curl -s -o /dev/null --max-time 1 "http://127.0.0.1:${PORT}"; then
    if [ -n "$vpid" ]; then
      echo "Vite is running (pid $vpid, port ${PORT})."
    else
      echo "Vite is running (port ${PORT})."
    fi
    running=1
  else
    echo "Vite is NOT running."
  fi

  if backend_is_running; then
    echo "Backend is running."
    running=1
  else
    echo "Backend is NOT running."
  fi

  # Everything this script starts is in one systemd group. Anything listed here
  # that the lines above did not report is a leftover; `stop` removes it.
  if command -v systemd-cgls >/dev/null 2>&1 \
      && systemctl --user is-active --quiet "$ASTROMETRICS_SLICE" 2>/dev/null; then
    echo
    echo "Processes in $ASTROMETRICS_SLICE:"
    systemd-cgls --user-unit "$ASTROMETRICS_SLICE" --no-pager 2>/dev/null || true
  else
    echo "Nothing is running in $ASTROMETRICS_SLICE."
  fi
  return 0
}

# --- Main Logic ---

case "$CMD" in
  start)
    ensure_prerequisites
    # A running app switches in place: hand the display, link or file to it.
    # `restart` stops everything first, so it never finds the app running.
    begin_start
    # Stop a previous frontend, but leave any running backend alone
    stop_frontend

    # Backend first: its launcher purges the shared log dir, which must happen
    # before Vite starts writing vite.log there.
    if ! launch_backend_bg; then
        echo "Backend failed to launch."
        exit 1
    fi
    start_vite_bg
    if ! wait_for_vite; then
        echo "Vite failed to start."
        stop_what_this_run_started
        exit 1
    fi
    # No wait for the backend here: the splash polls /api/ready, and Electron
    # reports a backend that died (see electron/backend_manager.js).
    start_electron_bg
    end_start
    echo "Astrometrics started. The splash screen stays up until the backend is ready."
    ;;
  stop)
    stop_all
    ;;
  restart)
    # No extra sleep needed here: stop_all (via stop_frontend's
    # wait_for_pid_exit calls and force-freed ports, and run_backend.sh's
    # own wait+SIGKILL+port-cleanup sequence) only returns once everything
    # is confirmed stopped, not just signaled.
    stop_all
    "$0" start "$PORT" ${APP_MODE:+--mode="$APP_MODE"} ${OPEN_URL:+"$OPEN_URL"} ${OPEN_FILE:+"$OPEN_FILE"}
    ;;
  status)
    status_check
    ;;
  foreground)
    ensure_prerequisites
    # Before anything is stopped: a second click on the desktop icon must not
    # free the ports of the run that is starting or open.
    begin_start
    echo "Starting in foreground..."
    kill_port_pids

    # stop_what_this_run_started, not stop_all: launch_backend_bg leaves an
    # already-running backend alone (see "Leaves an already-running backend
    # alone" above), so exiting this foreground session must not tear down a
    # backend some other concurrent session on this repo is relying on --
    # only the backend (and frontend) this invocation actually started.
    trap 'stop_what_this_run_started' EXIT INT TERM

    if ! launch_backend_bg; then
        echo "Backend failed to launch."
        exit 1
    fi
    start_vite_bg
    if ! wait_for_vite; then
        echo "Vite failed."
        exit 1
    fi

    start_electron_bg
    end_start

    epid=$(cat "$ELECTRON_PID_FILE")
    wait "$epid"
    ;;
esac
