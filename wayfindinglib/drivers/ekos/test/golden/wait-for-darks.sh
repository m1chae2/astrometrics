#!/bin/sh
# Keeps the camera connected and cooled until the darks are taken or given up.
cd /home/stellarmate/Pictures/.astrometrics-plans/darks || exit 0
waits() { [ "$(cat waiting 2>/dev/null)" = 20261224T230000_abc ]; }
waits || exit 0
echo 20261224T230000_abc > holding
waited=0
while waits && [ ! -e go-on ]; do
    if [ "$(find /home/stellarmate/Pictures/Dark/20261224T230000_abc -name '*.fits' 2>/dev/null | wc -l)" -ge 23 ]; then
        # The runs still in the queue then end at once.
        echo taken:20261224T230000_abc > waiting
        break
    fi
    # The next task in the queue goes on waiting.
    [ "$waited" -ge 3000 ] && exit 0
    sleep 5
    waited=$((waited + 5))
done
rm -f holding
exit 0
