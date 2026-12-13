#!/bin/bash
# Purpose: Prepare a Claude Code cloud session so it can run this repo's
# checks. Builds the Python 3.15 virtualenv the project requires, with the
# lint tools CI uses, and writes a marker file that agents can wait on.
#
# Description: Runs only in a remote (cloud) session. It is idempotent: a
# second run with the venv already present only brings it back in line with
# uv.lock. build/linux/setup_venv.sh installs uv
# and Python 3.15 itself, so the container's own Python (3.13, which cannot
# import this code) is not used. Front-end packages are installed when
# network allows; a failure there does not fail the hook.
set -euo pipefail

if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ]; then
  exit 0
fi

ROOT="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
cd "$ROOT"

log() { echo "[session-start] $*"; }

# ---------------------------------------------------------------------------
# 1. Project virtualenv through the repo's own script (uv, Python 3.15)
# ---------------------------------------------------------------------------
rm -f .venv/.ready
./build/linux/setup_venv.sh

# ruff, import-linter and Vale come with the dev group, at the versions in
# uv.lock that CI also runs.

# ---------------------------------------------------------------------------
# 2. Front-end packages (best effort; the Python suites do not need them)
# ---------------------------------------------------------------------------
if command -v npm >/dev/null 2>&1 && [ ! -d node_modules ]; then
  log "Installing npm packages (best effort)"
  npm install --no-audit --no-fund >/dev/null 2>&1 || log "npm install failed; UI checks are unavailable"
fi

# ---------------------------------------------------------------------------
# 3. Session environment and the ready marker
# ---------------------------------------------------------------------------
if [ -n "${CLAUDE_ENV_FILE:-}" ]; then
  {
    echo 'export PYTHONPATH="."'
    echo 'export ASTROMETRICS_TESTING="1"'
    echo 'export ASTROMETRICS_FAST_TEST="1"'
  } >> "$CLAUDE_ENV_FILE"
fi

touch .venv/.ready
log "Ready: .venv/bin/python, ruff, pytest, lint-imports"
