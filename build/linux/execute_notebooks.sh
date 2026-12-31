#!/usr/bin/env bash
# ==============================================================================
# Purpose: Execute the tutorial notebooks fresh, in place, and save their
# outputs. Run this locally -- where the FITS sample data lives -- before
# committing any change that touches a notebook or the library code it
# exercises. CI cannot run them (see build/documentation/check_notebook_outputs.py);
# it only checks that the committed outputs look like a clean run.
#
# The notebooks never touch the real library: each run first rebuilds a
# throwaway copy in library/notebook_run/ (build/documentation/notebook_library_copy.py)
# and points the notebooks at its settings file with ASTROMETRICS_CONFIG_PATH.
# Set NOTEBOOK_RUN_WITHOUT_DEFAULT_CONFIGURATION=1 to give the copy no default
# observatory configuration.
#
# Set NOTEBOOK_OUTPUT_FOLDER to write the run notebooks into that folder and
# leave the committed ones as they are (the picture check does this).
#
# Usage: ./build/linux/execute_notebooks.sh [notebook.ipynb ...]
#   With no argument, executes every notebook under documentation/notebooks/.
#   With paths, executes just those notebooks, in order, on one copy.
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
NOTEBOOKS_DIR="${REPO_ROOT}/documentation/notebooks"

if [ -x "${REPO_ROOT}/.venv/bin/jupyter" ]; then
    JUPYTER="${REPO_ROOT}/.venv/bin/jupyter"
elif command -v jupyter >/dev/null 2>&1; then
    JUPYTER="$(command -v jupyter)"
else
    echo "Error: jupyter not found in ${REPO_ROOT}/.venv/bin/ or on PATH."
    echo "Please run: ./build/linux/setup_venv.sh"
    exit 1
fi

if [ $# -ge 1 ]; then
    NOTEBOOKS=("$@")
else
    mapfile -t NOTEBOOKS < <(find "${NOTEBOOKS_DIR}" -name "*.ipynb" -not -path "*/.ipynb_checkpoints/*" | sort)
fi

if [ "${#NOTEBOOKS[@]}" -eq 0 ]; then
    echo "No notebooks found under ${NOTEBOOKS_DIR}."
    exit 1
fi

COPY_ARGUMENTS=()
if [ "${NOTEBOOK_RUN_WITHOUT_DEFAULT_CONFIGURATION:-0}" = "1" ]; then
    COPY_ARGUMENTS+=(--without-default-configuration)
fi
echo "Building the throwaway library in library/notebook_run/..."
ASTROMETRICS_CONFIG_PATH="$("${REPO_ROOT}/.venv/bin/python" \
    "${REPO_ROOT}/build/documentation/notebook_library_copy.py" \
    --project-root "${REPO_ROOT}" "${COPY_ARGUMENTS[@]}")"
export ASTROMETRICS_CONFIG_PATH
unset ASTROMETRICS_CONFIG
echo "Settings file: ${ASTROMETRICS_CONFIG_PATH}"

WHERE_ARGUMENTS=(--inplace)
if [ -n "${NOTEBOOK_OUTPUT_FOLDER:-}" ]; then
    mkdir -p "${NOTEBOOK_OUTPUT_FOLDER}"
    WHERE_ARGUMENTS=(--output-dir "$(cd "${NOTEBOOK_OUTPUT_FOLDER}" && pwd)")
fi

echo "Executing ${#NOTEBOOKS[@]} notebook(s)..."
failed=()
for nb in "${NOTEBOOKS[@]}"; do
    echo ""
    echo "=== ${nb#"${REPO_ROOT}"/} ==="
    if PYTHONPATH="${REPO_ROOT}" "${JUPYTER}" nbconvert \
        --to notebook --execute "${WHERE_ARGUMENTS[@]}" \
        --ExecutePreprocessor.timeout=600 \
        --ExecutePreprocessor.kernel_name=python3 \
        "${nb}"; then
        echo "OK"
    else
        echo "FAILED"
        failed+=("${nb#"${REPO_ROOT}"/}")
    fi
done

echo ""
if [ "${#failed[@]}" -gt 0 ]; then
    echo "${#failed[@]} notebook(s) failed to execute cleanly:"
    printf '  - %s\n' "${failed[@]}"
    echo ""
    echo "Fix the underlying issue, re-run this script, then git add the"
    echo "updated notebook(s) before committing."
    exit 1
fi

echo "All notebooks executed successfully. Review the diff and git add the"
echo "updated notebook(s) before committing."
