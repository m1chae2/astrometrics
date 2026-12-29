#!/usr/bin/env bash
# Purpose: Start the Pixel 9 emulator with its screen the same size on the monitor as on the real phone.
#
# The emulator remembers the size of its window, so the size is written again before each start.
# It is worked out from the primary monitor's width in pixels and millimeters, as xrandr reports them.
#
# Settings:
#   AVD           The virtual device to start (default Pixel_9).
#   ANDROID_HOME  The Android SDK (default ~/Android/Sdk).
# Further arguments are passed to the emulator.
set -euo pipefail

AVD="${AVD:-Pixel_9}"
ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}"
# Pixels per inch of the real Pixel 9's screen.
PHONE_PPI=422
INI="$HOME/.android/avd/$AVD.avd/emulator-user.ini"

# Scale = monitor pixels per inch / phone pixels per inch.
scale=$(xrandr --current | awk -v ppi="$PHONE_PPI" '
    / connected primary / {
        split($4, mode, "x")
        millimeters = $(NF - 2)
        sub(/mm$/, "", millimeters)
        if (millimeters > 0) printf "%.6f", mode[1] / millimeters * 25.4 / ppi
    }')

if [[ -n "$scale" && -f "$INI" ]]; then
    sed -i "s/^window\.scale.*/window.scale = $scale/" "$INI"
else
    echo "The monitor's size is unknown, so the emulator keeps its last window size." >&2
fi

exec "$ANDROID_HOME/emulator/emulator" -avd "$AVD" "$@"
