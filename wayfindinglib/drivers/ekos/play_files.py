"""Purpose: Take up the play of the mount's right ascension gears.

Description: Gears with play hold the telescope still for a while after the
mount moved east: the motor turns through the gap and the sky goes on. This
script, run on the telescope computer, closes the gap when guiding starts, so
that no picture is taken while it is open. It runs with this computer switched
off.

**How much.** It follows the motor's step count and works out the gap that is
surely open: a move east opens it, up to the play set; a move west closes it.
After a move east the telescope still goes with the motor for a while, so
tracking closes nothing for `CARRY_SECONDS`.

**How.** The mount's driver (EQMod) has a backlash option. It turns the motor
by the set number of steps and puts the step count back, when a motion turns
the axis round. A short move east with the option off, stopped with the option
on, makes it do so once, as tracking restarts. In the play the telescope does
not move, and the reported position stays right. The option is off before and
after, and the script releases the move, the option and the slew rate also
when it is stopped on the way (only ``kill -9`` cannot be caught).

It moves nothing unless the mount tracks, is not parked, slewing or moved by
hand, and the telescope is high enough. It only reacts to the guider and never
stops or starts Ekos's scheduler, so it does not take the scheduler lock
(`scheduler_lock`). While another holds it, to change tonight's plan or to end
the night, it moves nothing.

**Reading the mount.** One connection reports each value of the mount when it
changes, and nothing else is asked. A single question (``indi_getprop``) or a
command without its type (``indi_setprop``) makes the drivers send all their
properties again to everyone who listens, Ekos and PHD2 too. Such a question
also ends only when nothing more comes, which took 31 seconds in a test while
the mount slewed. So commands name their type.

**When it gives up for the night.** If the guide star ends up more than a
third of the play away in right ascension after a take-up, the take-up did not
work, and no more are made that night. This is no proof that the telescope
never moved: a shift during the take-up itself can happen before PHD2 has
chosen its star, and only a plate solve would show it.

Run it as ``sh take-up-play.sh MODE ...``:

- ``watch PLAY FLOOR PORT SEND``: for the night of one send, at each start of
  guiding. It ends at Stop, at dawn, with a new night, and when the night is
  over.
- ``center PLAY FLOOR PORT TOKEN``: for the app's own centering, which starts
  it before the first slew, and slews once `READY_NAME` holds the token: the
  script then has the mount's step count. It takes up once, when `GO_NAME`
  holds the token, and writes the outcome to `DONE_NAME`.
- ``off REASON``: no more take-ups tonight.

PLAY is the play in arcminutes, FLOOR the lowest altitude in degrees at which
the mount may be moved, and PORT that of the INDI server on the telescope
computer. Every action is written to `LOG_NAME` beside the script.
"""

from pathlib import PurePosixPath

from wayfindinglib.drivers.ekos.dawn_files import DAWN_NAME, OPEN_NAME, SEND_NAME, script_helpers
from wayfindinglib.drivers.ekos.scheduler_lock import LOCK_NAME, STALE_MINUTES

__all__ = [
    "CARRY_SECONDS",
    "DONE_NAME",
    "GO_NAME",
    "LOG_NAME",
    "OFF_NAME",
    "READY_NAME",
    "SCRIPT_NAME",
    "write_take_up_script",
]

SCRIPT_NAME = "take-up-play.sh"
"""The script."""

LOG_NAME = "take-up.log"
"""What the script did, a line each time."""

OFF_NAME = "take-up-off"
"""Holds the date of the night on which nothing is taken up any more."""

GO_NAME = "take-up-go"
"""Holds the token of the centering that asks for its take-up now, or
``end`` and the token when it asks for none."""

READY_NAME = "take-up-ready"
"""Holds the token of the centering whose script has the mount's step count."""

DONE_NAME = "take-up-done"
"""The token of the centering and the outcome of its take-up."""

_LAST_NAME = "take-up-last"
"""Changes with each take-up, so that another running script knows of it."""

CARRY_SECONDS = 50
"""The shortest time the telescope still goes with the motor after a move
east. The Ekos records show 55 to 106 seconds (measured 29 December 2026). The
shortest is taken, so that the gap is never thought larger than it is."""

_SCRIPT = """#!/bin/sh
# Takes up the play of the RA gears (written by Astrometrics, play_files.py).
cd "$(dirname "$0")" || exit 0
@HELPERS@
night() { date -d '12 hours ago' +%F; }
note() { echo "$(date '+%F %T') $*" >> @LOG@; }
off() { night > @OFF@; note "no more take-ups tonight: $*"; }
is_off() { [ "$(cat @OFF@ 2>/dev/null)" = "$(night)" ]; }

mode=$1
if [ "$mode" = off ]; then off "$2"; exit 0; fi
asked=$2 floor=$3 port=$4 key=$5
command -v stdbuf >/dev/null || { note "nothing is taken up: this computer has no stdbuf"; exit 0; }

monitor= stream=take-up.$$.stream partial= listened=0
# The mount, as last reported.
device= steps_turn= play=0 least=0 limit=0 way=1 state= tracking= parked= altitude=
west= east= north= south= rate= last= gap=0 slewed_at=0
acting= moving= old_rate= outcome=

# $1 is the type, -s or -n. With it, nothing is sent again to anyone.
put() { indi_setprop -h 127.0.0.1 -p "$port" "$1" "$device.$2" >/dev/null 2>&1; }
arcmin() { awk -v steps="$1" -v turn="$steps_turn" 'BEGIN { printf "%.1f", steps * 21600 / turn }'; }

# One connection that reports each value of the mount when it changes. Nothing
# else is asked: a question makes every driver send everything again to every
# program, and `indi_getprop` then waits until nothing comes, which with a
# mount that moves is many seconds.
listen() {
    [ -n "$monitor" ] && kill -0 "$monitor" 2>/dev/null && return 0
    # What moved unseen is unknown, so nothing is open for sure.
    state= tracking= parked= altitude= west= east= north= south= rate= last= gap=0 partial=
    [ $(($(date +%s) - listened)) -ge 30 ] || return 1
    listened=$(date +%s)
    : > "$stream"
    stdbuf -oL indi_getprop -h 127.0.0.1 -p "$port" -m -t 0 '*.CURRENTSTEPPERS.RAStepsCurrent' \\
        '*.STEPPERS.RASteps360' '*.GEOGRAPHIC_COORD.LAT' '*.EQUATORIAL_EOD_COORD._STATE' \\
        '*.TELESCOPE_TRACK_STATE.TRACK_ON' '*.TELESCOPE_PARK.PARK' '*.HORIZONTAL_COORD.ALT' \\
        '*.TELESCOPE_MOTION_WE.*' '*.TELESCOPE_MOTION_NS.*' '*.TELESCOPE_SLEW_RATE.*' \\
        >> "$stream" 2>/dev/null &
    monitor=$!
    exec 3< "$stream"
}

# Takes in one reported line. For the RA count it keeps the gap that is surely
# open: the steps the motor must turn west before the telescope follows.
take_in() {
    value=${1#*=}
    name=${1%%=*}
    case "$name" in
        *.CURRENTSTEPPERS.RAStepsCurrent) device=${name%%.CURRENTSTEPPERS.*} ;;
        # Another device with these properties is not the mount.
        *) case "$name" in "$device".*) ;; *) [ -z "$device" ] || return ;; esac ;;
    esac
    case "$name" in
        *.EQUATORIAL_EOD_COORD._STATE) state=$value ;;
        *.TELESCOPE_TRACK_STATE.TRACK_ON) tracking=$value ;;
        *.TELESCOPE_PARK.PARK) parked=$value ;;
        *.HORIZONTAL_COORD.ALT) altitude=$value ;;
        *.MOTION_WEST) west=$value ;;
        *.MOTION_EAST) east=$value ;;
        *.MOTION_NORTH) north=$value ;;
        *.MOTION_SOUTH) south=$value ;;
        *.TELESCOPE_SLEW_RATE.*) [ "$value" != On ] || rate=${name##*.} ;;
        # The counts rise toward the west in the north, toward the east in the south.
        *.GEOGRAPHIC_COORD.LAT) case "$value" in -*) way=-1 ;; *) way=1 ;; esac ;;
        *.STEPPERS.RASteps360) turn_is "${value%.*}" ;;
        *.CURRENTSTEPPERS.RAStepsCurrent) count_is "${value%.*}" ;;
    esac
}

turn_is() {
    case "$1" in ''|0|*[!0-9]*) return ;; esac
    steps_turn=$1
    # Never more than the play set, and never more than 1 degree.
    play=$(awk -v asked="$asked" -v turn="$steps_turn" \\
        'BEGIN { p = asked * turn / 21600; most = turn / 360; printf "%d", (p > most ? most : p) }')
    least=$((steps_turn / 21600))
    limit=$((play * 1296000 / steps_turn / 3))
}

count_is() {
    now=$1
    case "$now" in ''|*[!0-9]*) return ;; esac
    # Just after it connects, the driver shows made-up counts.
    if [ "$now" -lt 1000000 ] || [ "$play" -eq 0 ]; then last=; gap=0; return; fi
    if [ -n "$last" ]; then
        moved=$(( (now - last) * way ))
        if [ "$moved" -lt -20 ]; then
            slewed_at=$at  # East: a slew, or a move by hand.
        elif [ "$state" != Busy ] && [ "$moved" -le 400 ] && [ $((at - slewed_at)) -le @CARRY@ ]; then
            moved=0  # Tracking while the telescope still goes with the motor.
        fi
        gap=$((gap - moved))
        [ "$gap" -gt 0 ] || gap=0
        [ "$gap" -lt "$play" ] || gap=$play
    fi
    last=$now
}

# Takes in what was reported since the last look.
sample() {
    listen || return 1
    at=$(date +%s)
    while IFS= read -r line <&3; do
        take_in "$partial$line"
        partial=
    done
    partial=$partial$line
}

# Whether another is stopping or starting the scheduler (scheduler_lock).
changing() { [ -d @LOCK@ ] && [ -z "$(find @LOCK@ -maxdepth 0 -mmin +@STALE@ 2>/dev/null)" ]; }

# Says why the mount may not be moved now, or nothing.
blocked() {
    if changing; then echo "tonight's plan is being changed, or the night ends"; return; fi
    [ "$tracking" = On ] || { echo "the mount does not track"; return; }
    [ "$parked" = Off ] || { echo "the mount is parked or parking"; return; }
    [ "$state" != Busy ] || { echo "the mount is slewing"; return; }
    case "$west$east$north$south" in *On*) echo "the mount is moved by hand"; return ;; esac
    awk -v alt="$altitude" -v floor="$floor" 'BEGIN { exit !(alt != "" && alt + 0 >= floor + 0) }' \\
        || echo "the telescope is too low (${altitude:-unknown} degrees)"
}

release() {
    [ -n "$acting" ] || return 0
    # Only while it runs: a stop sent to a parking mount would end the park.
    [ -z "$moving" ] || put -s TELESCOPE_MOTION_WE.MOTION_EAST=Off
    put -s USEBACKLASH.USEBACKLASHRA=Off
    [ -z "$old_rate" ] || put -s "TELESCOPE_SLEW_RATE.$old_rate=On"
    acting= moving=
}

cleanup() {
    release
    # uutils' stdbuf stays and runs indi_getprop as its child; GNU's becomes it.
    [ -z "$monitor" ] || pkill -P "$monitor" 2>/dev/null || kill "$monitor" 2>/dev/null
    rm -f "$stream"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

# Turns the motor west by $1 steps without a change of the count.
take_up() {
    old_rate=$rate
    acting=1
    put -n "BACKLASH.BACKLASHRA=$1"
    put -s TELESCOPE_SLEW_RATE.1x=On
    put -s USEBACKLASH.USEBACKLASHRA=Off
    moving=1
    put -s TELESCOPE_MOTION_WE.MOTION_EAST=On
    sleep 0.3
    put -s USEBACKLASH.USEBACKLASHRA=On
    put -s TELESCOPE_MOTION_WE.MOTION_EAST=Off
    moving=
    sleep 3
    release
    # What was reported meanwhile is this take-up.
    sample
    gap=0
    mark=$(date +%s.%N)
    echo "$mark" > @LAST@
}

# Another script may have taken the gap up.
others() {
    seen_mark=$(cat @LAST@ 2>/dev/null)
    [ "$seen_mark" = "$mark" ] || { mark=$seen_mark; gap=0; }
}

# Takes up what is open, after a slew or a change under way. Sets `outcome`.
now_take_up() {
    outcome=nothing
    sample
    n=0
    while { [ "$state" = Busy ] || changing; } && [ "$n" -lt 30 ]; do
        sleep 1
        sample
        n=$((n + 1))
    done
    others
    if is_off; then outcome=off; note "nothing taken up: take-ups are off tonight"; return; fi
    if [ -z "$device" ] || [ "$gap" -lt "$least" ]; then note "nothing to take up"; return; fi
    size=$(arcmin "$gap")
    why=$(blocked)
    if [ -n "$why" ]; then outcome=blocked; note "not taken up: $why"; return; fi
    take_up "$gap"
    outcome="taken $size"
    note "took up $size arcmin of play"
}

mark=$(cat @LAST@ 2>/dev/null)

if [ "$mode" = center ]; then
    n=0
    told=
    while [ "$n" -lt 1200 ]; do
        case "$(cat @GO@ 2>/dev/null)" in
            "$key") break ;;
            "end $key") exit 0 ;;
        esac
        others
        sample
        # The app waits for this before it slews.
        [ -n "$told" ] || [ -z "$last" ] || { echo "$key" > @READY@; told=1; }
        sleep 1
        n=$((n + 1))
    done
    [ "$n" -lt 1200 ] || exit 0
    note "centering has ended"
    now_take_up
    echo "$key $outcome" > @DONE@.part && mv @DONE@.part @DONE@
    exit 0
fi

# A guider at rest: idle, aborted, connected, disconnected, calibration error.
rest() { case "$1" in 0|1|2|3|10) return 0 ;; esac; return 1; }
guides() { case "$1" in 12|13|14|15|16|19) return 0 ;; esac; return 1; }

previous= idle=0 ran= watch_until=0 high=0
note "watching the night of $key"
while :; do
    [ "$(cat @SEND@ 2>/dev/null)" = "$key" ] || { note "ended: stopped, or a new night"; exit 0; }
    [ "$(cat @DAWN@ 2>/dev/null)" != "$key" ] || { note "ended: dawn"; exit 0; }
    if running || [ "$(cat @OPEN@ 2>/dev/null)" = "$key" ]; then
        ran=1
        idle=0
    else
        idle=$((idle + 1))
    fi
    [ -z "$ran" ] || [ "$idle" -le 120 ] || { note "ended: the night is over"; exit 0; }
    [ -n "$ran" ] || [ "$idle" -le 900 ] || { note "ended: the night never started"; exit 0; }
    others
    sample
    status=$(value $guide Ekos.Guide status)
    if [ -n "$status" ]; then
        if rest "$previous" && ! rest "$status"; then
            note "guiding starts"
            now_take_up
            case "$outcome" in taken*) watch_until=$(($(date +%s) + 300)); high=0 ;; esac
        fi
        previous=$status
    fi
    # A take-up that did not work shows as the guide star sliding away.
    if [ "$(date +%s)" -lt "$watch_until" ] && guides "$previous"; then
        error=$(busctl --user get-property org.kde.kstars "$guide" org.kde.kstars.Ekos.Guide axisDelta \\
            2>/dev/null | awk '{print $3}')
        if awk -v e="$error" -v most="$limit" 'BEGIN { e += 0; if (e < 0) e = -e; exit !(e > most) }'; then
            high=$((high + 1))
        else
            high=0
        fi
        if [ "$high" -ge 3 ]; then
            off "the guide star went $error arcsec away in right ascension after a take-up (limit $limit)"
            watch_until=0
        fi
    fi
    sleep 1
done
"""


def write_take_up_script(folder: str) -> dict[str, str]:
    """Write the take-up script.

    Parameters
    ----------
    folder : `str`
        The fixed folder of the dark files on the telescope computer, which
        also holds the names that tell whether a night still runs.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The text of the script, by path.
    """
    script = _SCRIPT
    for mark, text in (
        ("@HELPERS@", script_helpers()),
        ("@LOG@", LOG_NAME),
        ("@OFF@", OFF_NAME),
        ("@GO@", GO_NAME),
        ("@READY@", READY_NAME),
        ("@DONE@", DONE_NAME),
        ("@LAST@", _LAST_NAME),
        ("@LOCK@", LOCK_NAME),
        ("@STALE@", str(STALE_MINUTES)),
        ("@SEND@", SEND_NAME),
        ("@DAWN@", DAWN_NAME),
        ("@OPEN@", OPEN_NAME),
        ("@CARRY@", str(CARRY_SECONDS)),
    ):
        script = script.replace(mark, text)
    return {str(PurePosixPath(folder) / SCRIPT_NAME): script}
