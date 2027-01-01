#!/bin/sh
# Purpose: Start PHD2, also after a power cut.
#
# It runs on the telescope computer, from the desktop's autostart. PHD2 writes
# its process number to ~/phd2.1 and removes the file when it quits. After a
# power cut the file stays. When another program has that number by then, PHD2
# takes it for a second copy of itself and waits for an answer on a screen that
# nobody watches. So the file is removed first, unless a PHD2 has the number.
set -u
file="$HOME/phd2.1"
if [ -f "$file" ]; then
    number=$(tr -cd '0-9' < "$file")
    case "$(cat "${PHD2_PROC:-/proc}/$number/comm" 2>/dev/null)" in
        phd2*) exit 0 ;;  # It runs already.
        *) rm -f "$file" ;;
    esac
fi
exec phd2
