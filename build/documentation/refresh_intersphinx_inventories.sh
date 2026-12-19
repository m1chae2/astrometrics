#!/usr/bin/env bash
# ==============================================================================
# Purpose: Download fresh copies of the intersphinx inventories (objects.inv)
# that documentation/conf.py falls back to when a documentation site is down.
#
# Usage: build/documentation/refresh_intersphinx_inventories.sh
#
# Keep the list below in step with `intersphinx_mapping` in documentation/conf.py.
# ==============================================================================
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEST="${REPO_ROOT}/documentation/intersphinx_inventories"
mkdir -p "${DEST}"

# name=base URL of the project's documentation
SITES=(
    "python=https://docs.python.org/3"
    "astropy=https://docs.astropy.org/en/stable"
    "numpy=https://numpy.org/doc/stable"
    "scipy=https://docs.scipy.org/doc/scipy"
    "matplotlib=https://matplotlib.org/stable"
)

for entry in "${SITES[@]}"; do
    name="${entry%%=*}"
    url="${entry#*=}/objects.inv"
    echo "Downloading ${url}"
    # Write to a temporary file first so a failed download keeps the old copy.
    curl --fail --silent --show-error --location --max-time 120 \
        --output "${DEST}/${name}.inv.tmp" "${url}"
    mv "${DEST}/${name}.inv.tmp" "${DEST}/${name}.inv"
done
ls -l "${DEST}"
