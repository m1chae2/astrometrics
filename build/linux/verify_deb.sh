#!/usr/bin/env bash
# verify_deb.sh
# Checks the contents of the .deb that build_astrometrics.sh makes: the app
# window, the built UI and the bundled backend program must all be inside.
#
# Usage:
#   ./build/linux/verify_deb.sh              - check the newest .deb under out/make/deb
#   ./build/linux/verify_deb.sh <file.deb>   - check the given file

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT_DIR"

DEB_FILE="${1:-}"
if [ -z "$DEB_FILE" ]; then
  DEB_FILE="$(find out/make/deb -type f -name '*.deb' -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -n 1 | cut -d' ' -f2-)"
fi
if [ -z "$DEB_FILE" ] || [ ! -f "$DEB_FILE" ]; then
  echo "Error: no .deb found. Run ./build/linux/build_astrometrics.sh first, or name the file." >&2
  exit 1
fi

echo "=== Checking $DEB_FILE ==="
dpkg-deb --info "$DEB_FILE" | sed -n '/Package:/,/Description:/p'
CONTENTS="$(dpkg-deb -c "$DEB_FILE" | awk '{print $NF}')"

status=0
check() {
  # $1: description, $2: extended regular expression for a packaged path.
  if grep -Eq "$2" <<<"$CONTENTS"; then
    echo "✓ $1"
  else
    echo "✗ $1 is missing (no path matches $2)" >&2
    status=1
  fi
}

check "App window (Electron executable)" '/astrometrics$'
check "Built UI (dist/index.html)" '/resources/app(\.asar)?/dist/index\.html$|/resources/app\.asar$'
check "Bundled backend program (dist/backend/backend)" '/dist/backend/backend$'
check "Desktop entry" '^\./usr/share/applications/.*\.desktop$'

if [ "$status" -eq 0 ]; then
  echo "✓ Verification complete."
fi
exit "$status"
