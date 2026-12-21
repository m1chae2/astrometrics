#!/usr/bin/env bash
# ==============================================================================
# Purpose: Build one PDF of the documentation for each navigation group.
# ==============================================================================
#
# Each captioned group of documentation/index.rst (Introduction, Astronomy
# basics, Pipelines and so on) becomes one PDF. The script runs the Sphinx
# LaTeX builder, then XeLaTeX through latexmk. It needs a TeX installation with
# XeLaTeX, latexmk and the GNU FreeFont fonts (Debian and Ubuntu packages
# latexmk, texlive-xetex, texlive-latex-extra, texlive-fonts-recommended,
# fonts-freefont-otf) and rsvg-convert (librsvg2-bin), which turns the SVG diagrams into PDF.
#
# Usage: build/linux/build_pdfs.sh [output folder]
# The PDFs are copied to the output folder, documentation/_build/pdf by default.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

DOCS_DIR="${REPO_ROOT}/documentation"
LATEX_DIR="${DOCS_DIR}/_build/latex"
OUTPUT_DIR="${1:-${DOCS_DIR}/_build/pdf}"

if [ -x "${REPO_ROOT}/.venv/bin/sphinx-build" ]; then
    SPHINX_BUILD="${REPO_ROOT}/.venv/bin/sphinx-build"
elif command -v sphinx-build >/dev/null 2>&1; then
    SPHINX_BUILD="$(command -v sphinx-build)"
else
    echo "Error: sphinx-build not found in ${REPO_ROOT}/.venv/bin/ or on PATH."
    exit 1
fi

echo "Writing the LaTeX files..."
rm -rf "${LATEX_DIR}"
ASTROMETRICS_PDF_BUILD=1 "${SPHINX_BUILD}" -b latex "${DOCS_DIR}" "${LATEX_DIR}"

echo "Building the PDFs..."
# latexmk runs XeLaTeX as often as the table of contents and references need.
make -C "${LATEX_DIR}" all-pdf LATEXMKOPTS="-interaction=nonstopmode -halt-on-error"

mkdir -p "${OUTPUT_DIR}"
cp "${LATEX_DIR}"/astrometrics_*.pdf "${OUTPUT_DIR}/"
echo "PDFs written to ${OUTPUT_DIR}:"
ls -1 "${OUTPUT_DIR}"
