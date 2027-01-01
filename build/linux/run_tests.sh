#!/usr/bin/env bash
# =============================================================================
# Purpose: Single definition of this repo's Python test suites.
#
# Both CI and local runs invoke this script, so "it passed on my machine" and
# "it passed in CI" mean the same thing. Previously the workflows ran whole
# packages (`pytest astrometricslib/`) while local runs habitually targeted
# only `astrometricslib/test/` -- a much narrower selection that silently
# skipped entire directories, and let a broken test reach CI unnoticed.
#
# Usage:
#   ./build/linux/run_tests.sh                 # every suite, no coverage
#   ./build/linux/run_tests.sh astrometricslib # one suite
#   COVERAGE=1 ./build/linux/run_tests.sh backend
#
# Suites: astrometricslib, wayfindinglib, backend, mcp_servers, simulator, build_tpm, build_linux, build_windows.
# "all" runs every one. A bare `pytest` collects the same tests, because
# `testpaths` in pyproject.toml names the same folders (a test checks this).
#
# Any additional arguments are forwarded to pytest, e.g.
#   ./build/linux/run_tests.sh wayfindinglib -k visibility
#
# Parallel runs (needs pytest-xdist, which setup_venv.sh installs): set
# PYTEST_WORKERS to a worker count, or to "auto" for one per core, e.g.
#   PYTEST_WORKERS=8 ./build/linux/run_tests.sh astrometricslib
# The Linux CI jobs set PYTEST_WORKERS=auto. Unset, the tests run one at a
# time.
#
# Splitting one suite across jobs: set PYTEST_TARGETS to the folders to run
# instead of the suite's own, e.g. the astrometricslib CI workflow runs two
# halves in parallel jobs:
#   PYTEST_TARGETS="astrometricslib/pipelines/stacking" ./build/linux/run_tests.sh astrometricslib
# =============================================================================

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

PYTEST="${PYTEST:-$ROOT_DIR/.venv/bin/pytest}"
if [ ! -x "$PYTEST" ]; then
  PYTEST="python -m pytest"
fi

# The test harness must never touch the real image library or the network.
export PYTHONPATH="${PYTHONPATH:-.}"
export ASTROMETRICS_TESTING="${ASTROMETRICS_TESTING:-1}"
export ASTROMETRICS_FAST_TEST="${ASTROMETRICS_FAST_TEST:-1}"

# Matplotlib keeps its list of fonts in a cache folder. The root conftest.py
# moves the cache folder into a new temporary folder for every test process,
# so without this each pytest worker, and each child process a test starts,
# would rebuild the font list first (several seconds each time). This folder
# holds only Matplotlib's own font list, never test data, so it is kept
# between runs and shared by all workers.
export MPLCONFIGDIR="${MPLCONFIGDIR:-${XDG_CACHE_HOME:-$HOME/.cache}/astrometrics-tests/matplotlib}"
mkdir -p "$MPLCONFIGDIR"

SUITE="${1:-all}"
[ $# -gt 0 ] && shift

# Per-suite pytest targets. Keep these in step with the paths the workflows
# report coverage for; they are the authoritative definition of each suite.
suite_targets() {
  case "$1" in
    astrometricslib) echo "astrometricslib/" ;;
    wayfindinglib)   echo "wayfindinglib/" ;;
    backend)         echo "backend/tests/" ;;
    mcp_servers)     echo "mcp_servers/" ;;
    simulator)       echo "simulator/" ;;
    build_tpm)       echo "build/tpm/test/" ;;
    build_linux)     echo "build/linux/siril_gpu/test/" ;;
    build_windows)   echo "build/windows/test/" ;;
    *) echo "unknown suite: $1" >&2; return 1 ;;
  esac
}

run_suite() {
  local suite="$1"; shift
  local targets
  targets="${PYTEST_TARGETS:-$(suite_targets "$suite")}"

  local coverage_args=()
  if [ "${COVERAGE:-0}" = "1" ]; then
    coverage_args=(
      "--cov=$suite"
      "--cov-report=term-missing"
      "--cov-report=xml:coverage.xml"
    )
  fi

  echo "=== $suite ==="
  # shellcheck disable=SC2086 -- targets intentionally word-splits into args.
  local worker_args=()
  if [ -n "${PYTEST_WORKERS:-}" ]; then
    worker_args=(-n "$PYTEST_WORKERS")
  fi
  $PYTEST ${coverage_args[@]+"${coverage_args[@]}"} ${worker_args[@]+"${worker_args[@]}"} $targets "$@"
}

case "$SUITE" in
  all)
    # Coverage is per-package and each run overwrites coverage.xml, so the
    # combined run is for local use and leaves coverage to the CI jobs.
    for suite in astrometricslib wayfindinglib backend mcp_servers simulator build_tpm build_linux build_windows; do
      COVERAGE=0 run_suite "$suite" "$@"
    done
    ;;
  astrometricslib|wayfindinglib|backend|mcp_servers|simulator|build_tpm|build_linux|build_windows)
    run_suite "$SUITE" "$@"
    ;;
  *)
    echo "Usage: $0 [all|astrometricslib|wayfindinglib|backend|mcp_servers|simulator|build_tpm|build_linux|build_windows] [pytest args...]" >&2
    exit 2
    ;;
esac
