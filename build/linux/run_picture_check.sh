#!/usr/bin/env bash
# ==============================================================================
# Purpose: Prove that Astrometrics and the real Siril work together on real
# frames. It runs the M 13 tutorial notebook fresh (stacking, plate solving,
# photometry, spectroscopy) with a throwaway home folder and no network, and
# then checks what the notebook made
# (astrometricslib/test/golden/test_golden_m13_notebook.py).
# GitHub runs it in .github/workflows/integration-pictures.yml.
#
# The run never reads or writes your settings, library, database or catalog
# cache. It does delete library/notebook_run/, as every notebook run does.
#
# Needs: ./build/linux/setup_venv.sh, the sample frames (git lfs pull), Siril
# 1.4 as a Flatpak, Siril's Gaia catalog (./build/linux/setup_siril_catalog.sh)
# and the stored catalog answers.
#
# Usage: ./build/linux/run_picture_check.sh [--test-only] [pytest arguments]
#   --test-only  check the last run again without running the notebook
# Environment:
#   PICTURE_CHECK_FOLDER           the throwaway folder of the run
#                                  (default: ~/.cache/astrometrics/picture_check)
#   PICTURE_CHECK_CATALOG_ANSWERS  the folder of the stored catalog answers
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PYTHON="${REPO_ROOT}/.venv/bin/python"
NOTEBOOK="documentation/notebooks/astrometrics/user_guide/06_full_run_m13.ipynb"
TEST_FILE="astrometricslib/test/golden/test_golden_m13_notebook.py"
RUN_FOLDER="${PICTURE_CHECK_FOLDER:-${XDG_CACHE_HOME:-$HOME/.cache}/astrometrics/picture_check}"
ANSWERS="${PICTURE_CHECK_CATALOG_ANSWERS:-${REPO_ROOT}/astrometricslib/test/notebook_run/catalog_answers}"
SIRIL_COMMAND="flatpak run --command=siril-cli org.siril.Siril"

die() { echo "[run_picture_check] ERROR: $*" >&2; exit 1; }

# A machine without a desktop has no session bus. Siril starts the star removal
# program through it, so the check starts a bus of its own. That bus always gets
# its own runtime folder: Flatpak mounts a folder there, and when the bus ends,
# the mount of a desktop that uses the same folder would go with it. Flatpak also
# puts sockets there, and a socket's path may hold only 107 characters, so the
# folder is a short one in /tmp.
if [ -z "${XDG_RUNTIME_DIR:-}" ] || [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]; then
    MADE_RUNTIME_DIR="$(mktemp -d /tmp/picture-check.XXXXXX)"
    export XDG_RUNTIME_DIR="${MADE_RUNTIME_DIR}"
    # A Wayland screen is a socket in the folder that was just replaced.
    unset WAYLAND_DISPLAY
    # This runs after the bus has ended, so nothing still holds a mount in the
    # folder.
    trap 'rm -rf "${MADE_RUNTIME_DIR}" 2>/dev/null || true' EXIT
    status=0
    dbus-run-session -- "${BASH_SOURCE[0]}" "$@" || status=$?
    exit "${status}"
fi
# The stack runs in Siril's window program, which stops at once without a
# screen, so a machine without one gets a virtual screen.
if [ -z "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    command -v xvfb-run > /dev/null || die "No screen, and xvfb-run is not installed (package xvfb)."
    status=0
    xvfb-run --auto-servernum "${BASH_SOURCE[0]}" "$@" || status=$?
    exit "${status}"
fi

TEST_ONLY=0
if [ "${1:-}" = "--test-only" ]; then
    TEST_ONLY=1
    shift
fi

cd "${REPO_ROOT}"
[ -x "${PYTHON}" ] || die "No virtual environment. Run ./build/linux/setup_venv.sh first."
[ -d "${ANSWERS}" ] || die "No stored catalog answers in ${ANSWERS}. The check never asks online."

# Found with your own home, before the run gets a home of its own.
GAIA_CATALOG="$(PYTHONPATH="${REPO_ROOT}" "${PYTHON}" -c \
    'from astrometricslib._internal.drivers.siril.core.program import find_local_gaia_catalog as find
print(find() or "")')"
[ -n "${GAIA_CATALOG}" ] || die "Siril's Gaia catalog is missing. Run ./build/linux/setup_siril_catalog.sh."

# The folder is emptied, so only a new, empty or earlier run folder is taken.
MARKER="${RUN_FOLDER}/.picture-check"
if [ "${TEST_ONLY}" = 0 ]; then
    if [ -d "${RUN_FOLDER}" ] && [ ! -f "${MARKER}" ] && [ -n "$(ls -A "${RUN_FOLDER}")" ]; then
        die "${RUN_FOLDER} is not a picture check folder, so it is left alone."
    fi
    rm -rf "${RUN_FOLDER}"
    mkdir -p "${RUN_FOLDER}"
    touch "${MARKER}"
fi
[ -f "${MARKER}" ] || die "No earlier run in ${RUN_FOLDER}."
RUN_FOLDER="$(cd "${RUN_FOLDER}" && pwd)"

export HOME="${RUN_FOLDER}/home"
export XDG_CACHE_HOME="${HOME}/.cache"
export XDG_DATA_HOME="${HOME}/.local/share"
export XDG_CONFIG_HOME="${HOME}/.config"
export XDG_STATE_HOME="${HOME}/.local/state"
export TMPDIR="${RUN_FOLDER}/tmp"
export ASTROMETRICS_OFFLINE=1
export ASTROMETRICS_SCRIPTS_DIR="${RUN_FOLDER}/scripts"
export ASTROMETRICS_CONFIG_PATH="${RUN_FOLDER}/astrometrics.config.toml"
unset ASTROMETRICS_CONFIG
mkdir -p "${XDG_CACHE_HOME}" "${XDG_CONFIG_HOME}" "${XDG_STATE_HOME}" "${TMPDIR}"

if [ "${TEST_ONLY}" = 0 ]; then
    # The settings are the template's, with the Flatpak Siril. GraXpert and
    # the denoise program stay unset, as in the template.
    sed "s|^siril_executable = .*|siril_executable = \"${SIRIL_COMMAND}\"|" \
        astrometricslib/astrometrics.config.example.toml > "${ASTROMETRICS_CONFIG_PATH}"
    grep -qF "siril_executable = \"${SIRIL_COMMAND}\"" "${ASTROMETRICS_CONFIG_PATH}" \
        || die "The settings template has no siril_executable line."

    # Siril's own settings name our test-only stand-in for StarNet2.
    STARNET="$("${PYTHON}" astrometricslib/test/notebook_run/starnet_stand_in.py --install "${RUN_FOLDER}/starnet")"
    SIRIL_SETTINGS="${HOME}/.var/app/org.siril.Siril/config/siril"
    mkdir -p "${SIRIL_SETTINGS}" "${XDG_DATA_HOME}/astrometrics/siril"
    printf '[core]\nstarnet_exe=%s\n' "${STARNET}" > "${SIRIL_SETTINGS}/config.1.4.ini"
    ln -s "${GAIA_CATALOG}" "${XDG_DATA_HOME}/astrometrics/siril/$(basename "${GAIA_CATALOG}")"

    PYTHONPATH="${REPO_ROOT}" "${PYTHON}" -m astrometricslib.test.notebook_run.load_catalog_answers \
        "${ANSWERS}" "${RUN_FOLDER}"
    NOTEBOOK_OUTPUT_FOLDER="${RUN_FOLDER}/executed" "${SCRIPT_DIR}/execute_notebooks.sh" "${NOTEBOOK}"
fi

# The checks read the library the notebook made. --confcutdir keeps the
# repository's test settings, which would replace it, out of this run.
ASTROMETRICS_CONFIG_PATH="${REPO_ROOT}/library/notebook_run/astrometrics.config.toml" \
ASTROMETRICS_PICTURE_RUN="${RUN_FOLDER}" \
ASTROMETRICS_PICTURE_CATALOG_ANSWERS="${ANSWERS}" \
    "${PYTHON}" -m pytest -o addopts="" -v -rfEs -p no:cacheprovider \
    --confcutdir="${REPO_ROOT}/astrometricslib/test/golden" "${TEST_FILE}" "$@" \
    | tee "${RUN_FOLDER}/tests.log"

# A check that was skipped proved nothing. Only pytest's own lines are read.
if grep -qE '^SKIPPED|^=+ .*[0-9]+ skipped' "${RUN_FOLDER}/tests.log"; then
    die "A check was skipped."
fi
