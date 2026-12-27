#!/bin/sh
# Purpose: let the simulated main camera draw faint stars.
#
# The INDI camera simulators ask the star catalog (gsc) for stars down to
# magnitude 11 only, when the camera's field reaches more than 60 arcminutes
# from its center. A real 3 second frame of the main camera shows about as many
# stars as there are to magnitude 12.5 (frames of the Mirfak, Mirach and Navi
# fields, 2026-09-25). This stands in front of gsc and raises the limit to
# that. The guide camera's field is wider (more than 75 arcminutes) and is
# left as it is, because guiding works with the stars it has.

PATH=$(printf '%s' "$PATH" | tr ':' '\n' | grep -vxF "$(dirname "$0")" | paste -sd: -)

radius=0
previous=
for word in "$@"; do
    [ "$previous" = "-r" ] && radius=${word%.*}
    previous=$word
done

if [ "$radius" -lt 75 ]; then
    first=yes
    previous=
    for word in "$@"; do
        [ -n "$first" ] && set -- && first=
        case "$previous:$word" in
            *:-*) set -- "$@" "$word" ;;
            0:11.00) set -- "$@" 12.50 ;;
            *) set -- "$@" "$word" ;;
        esac
        previous=$word
    done
fi

exec gsc "$@"
