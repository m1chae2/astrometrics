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
# Install, from the computer that runs the app:
#   ssh <telescope> 'cat > /tmp/health_recorder.sh && sh /tmp/health_recorder.sh install' < health_recorder.sh
# Remove (the recorded file stays):
#   ssh <telescope> 'sh ~/.local/bin/astrometrics-health remove'
set -u

folder="$HOME/.local/share/astrometrics-health"
file="$folder/health.csv"
program="$HOME/.local/bin/astrometrics-health"
units="$HOME/.config/systemd/user"
name="astrometrics-health"
# About two weeks of a computer that is always on, and at most about 1.5 MB.
most_lines=20000
kept_lines=10000

# One number of the power box, through INDI; empty when it cannot be read.
power_box() {
    timeout 10 indi_getprop -1 -t 3 "*.$1" 2>/dev/null | head -n 1 | grep -E '^-?[0-9]+(\.[0-9]+)?$'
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

install_schedule() {
    if [ "$0" != "$program" ]; then
        mkdir -p "$(dirname "$program")" && cp "$0" "$program" || exit 1
    fi
    if command -v crontab >/dev/null 2>&1; then
        { crontab -l 2>/dev/null | grep -v "$name"; echo "* * * * * sh \"$program\" record"; } | crontab -
        echo "Installed: cron runs it every minute."
    else
        mkdir -p "$units" || exit 1
        printf '[Unit]\nDescription=Astrometrics health record\n[Service]\nType=oneshot\nExecStart=/bin/sh %%h/.local/bin/%s record\n' \
            "$name" > "$units/$name.service"
        printf '[Unit]\nDescription=Astrometrics health record, every minute\n[Timer]\nOnCalendar=minutely\n[Install]\nWantedBy=timers.target\n' \
            > "$units/$name.timer"
        systemctl --user daemon-reload && systemctl --user enable --now "$name.timer" || exit 1
        echo "Installed: a user systemd timer runs it every minute."
    fi
}

remove_schedule() {
    if command -v crontab >/dev/null 2>&1; then
        crontab -l 2>/dev/null | grep -v "$name" | crontab -
    fi
    if [ -f "$units/$name.timer" ]; then
        systemctl --user disable --now "$name.timer"
        rm -f "$units/$name.timer" "$units/$name.service"
        systemctl --user daemon-reload
    fi
    rm -f "$program"
    echo "Removed. The recorded file stays in $folder."
}

case "${1:-}" in
    record) record ;;
    install) install_schedule ;;
    remove) remove_schedule ;;
    *)
        echo "Use: $0 record | install | remove" >&2
        exit 2
        ;;
esac
