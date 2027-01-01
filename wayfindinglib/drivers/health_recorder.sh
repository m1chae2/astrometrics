#!/bin/sh
# Purpose: Record how the telescope computer and its power did, once a minute.
#
# It runs on the telescope computer (the Raspberry Pi), not on the computer
# that runs the app. Each run adds one line to a file: the clock, how long the
# computer has been running, the id of this start, the power box's voltage and
# energy count, and the processor's temperature. It only reads: it never
# changes a device, and it records nothing else. It trims its own file. The app
# copies the file with the logs, and works without it.
#
# At each start of the computer it also has pi_setup.py fill in what had to
# wait until PHD2 and KStars were closed (telescope_setup/pi_setup.py).
#
# The app puts it there and keeps it up to date by itself
# (wayfindinglib/observatory/control/computer_setup.py). cron runs it also with
# nobody logged in, and again after a restart. Without cron, a systemd timer of
# the user runs it; with nobody logged in that needs "lingering", which this
# script turns on for the user.
#
# Install by hand, from the computer that runs the app:
#   ssh <telescope> 'cat > /tmp/health_recorder.sh && sh /tmp/health_recorder.sh install' < health_recorder.sh
# Remove (the recorded file stays; the app installs it again):
#   ssh <telescope> 'sh ~/.local/bin/astrometrics-health remove'
set -u

folder="$HOME/.local/share/astrometrics-health"
file="$folder/health.csv"
program="$HOME/.local/bin/astrometrics-health"
units="$HOME/.config/systemd/user"
name="astrometrics-health"
job_command="sh \"$program\" record"
job_line="* * * * * $job_command"
boot_command="sh \"$program\" boot"
boot_line="@reboot $boot_command"
# About two weeks of a computer that is always on, and at most about 1.5 MB.
most_lines=20000
kept_lines=10000

# One number of the power box, through INDI; empty when it cannot be read.
# With a "*" for the device, indi_getprop answers "device.property.name=value".
power_box() {
    timeout 10 indi_getprop -1 -t 3 "*.$1" 2>/dev/null | head -n 1 | sed 's/^.*=//' |
        grep -E '^-?[0-9]+(\.[0-9]+)?$'
}

record() {
    mkdir -p "$folder" || exit 1
    voltage=$(power_box POWER_SENSORS.SENSOR_VOLTAGE)
    energy=$(power_box POWER_STATISTICS.STATS_WATT_HOURS)
    thousandths=$(cat "${HEALTH_SYS:-/sys}/class/thermal/thermal_zone0/temp" 2>/dev/null)
    degrees=""
    if [ -n "$thousandths" ]; then
        degrees=$(awk -v value="$thousandths" 'BEGIN { printf "%.1f", value / 1000 }')
    fi
    running=$(cut -d ' ' -f 1 "${HEALTH_PROC:-/proc}/uptime")
    start=$(cat "${HEALTH_PROC:-/proc}/sys/kernel/random/boot_id")
    echo "$(date +%s),$running,$start,$voltage,$energy,$degrees" >> "$file"
    if [ "$(wc -l < "$file")" -gt "$most_lines" ]; then
        tail -n "$kept_lines" "$file" > "$file.new" && mv "$file.new" "$file"
    fi
}

has_cron() {
    command -v crontab >/dev/null 2>&1
}

# The user's list of timed jobs, into $table. It fails when the list cannot be
# read, so that nothing is ever written over what is there.
read_table() {
    table=$(crontab -l 2>/dev/null) && return 0
    table=""
    LC_ALL=C crontab -l 2>&1 >/dev/null | grep -q "no crontab"
}

# The list without the jobs of this program.
other_jobs() {
    if [ -n "$table" ]; then
        printf '%s\n' "$table" | grep -v -F -e "$job_command" -e "$boot_command"
    fi
}

listed() {
    printf '%s\n' "$table" | grep -q -x -F "$1"
}

# systemctl finds the user's own systemd with this, which a session may lack.
reach_systemd() {
    XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    export XDG_RUNTIME_DIR
}

is_scheduled() {
    if has_cron; then
        read_table && listed "$job_line" && listed "$boot_line"
    else
        reach_systemd
        systemctl --user is-enabled "$name.timer" >/dev/null 2>&1
    fi
}

# The checksum of this copy, when it runs by the clock. The app asks this to
# know whether there is anything to install.
state() {
    is_scheduled && sha256sum "$0" | cut -d ' ' -f 1
}

# Run by cron at each start of the computer, before the desktop opens KStars.
boot() {
    setup="$HOME/.local/share/astrometrics-setup"
    if [ -f "$setup/pi_setup.py" ]; then
        python3 "$setup/pi_setup.py" apply > "$setup/boot.log" 2>&1
    fi
}

install_schedule() {
    if [ "$0" != "$program" ]; then
        mkdir -p "$(dirname "$program")" && cp "$0" "$program.new" && mv "$program.new" "$program" || exit 1
    fi
    if has_cron; then
        if ! is_scheduled; then
            if ! read_table; then
                echo "The list of timed jobs could not be read, so it was left as it is." >&2
                exit 1
            fi
            { other_jobs; echo "$job_line"; echo "$boot_line"; } | crontab - || exit 1
        fi
        echo "Installed: cron runs it every minute."
    else
        reach_systemd
        mkdir -p "$units" || exit 1
        printf '[Unit]\nDescription=Astrometrics health record\n[Service]\nType=oneshot\nExecStart=/bin/sh %%h/.local/bin/%s record\n' \
            "$name" > "$units/$name.service"
        printf '[Unit]\nDescription=Astrometrics health record, every minute\n[Timer]\nOnCalendar=minutely\n[Install]\nWantedBy=timers.target\n' \
            > "$units/$name.timer"
        systemctl --user daemon-reload && systemctl --user enable --now "$name.timer" || exit 1
        # Lingering starts the user's timers at boot, with nobody logged in.
        if loginctl enable-linger >/dev/null 2>&1; then
            echo "Installed: a user systemd timer runs it every minute."
        else
            echo "Installed: a user systemd timer runs it every minute, only while somebody is logged in."
        fi
    fi
}

remove_schedule() {
    if has_cron && read_table && printf '%s\n' "$table" | grep -q -F "$program"; then
        other_jobs | crontab -
    fi
    if [ -f "$units/$name.timer" ]; then
        reach_systemd
        systemctl --user disable --now "$name.timer"
        rm -f "$units/$name.timer" "$units/$name.service"
        systemctl --user daemon-reload
    fi
    rm -f "$program"
    echo "Removed. The recorded file stays in $folder."
}

case "${1:-}" in
    record) record ;;
    boot) boot ;;
    state) state ;;
    install) install_schedule ;;
    remove) remove_schedule ;;
    *)
        echo "Use: $0 record | boot | state | install | remove" >&2
        exit 2
        ;;
esac
