#!/bin/sh
# Purpose: Keep the telescope computer's clock right: internet time, else GPS.
#
# Astrometrics puts this on the telescope computer and runs it there. The
# computer keeps no time when switched off, so chrony takes the time from the
# internet, and without internet from the GPS receiver, which gpsd reads.
#
#   check                 say what is missing; needs no administrator rights
#   apply ITEM...         set it up; asks sudo for the rights when it must
#   auto ITEM...          the same where sudo asks no password, with a log
#   ask ITEM...           the same in a terminal: says what it does and waits
#
# ITEM is chrony or gpsd. Only what is missing is changed, a copy of each
# changed file is kept, and a service is restarted only when its file changed.
set -u

root="${CLOCK_ROOT:-}"
chrony_folder="$root/etc/chrony"
gps_conf="$chrony_folder/conf.d/gps.conf"
gpsd_file="$root/etc/default/gpsd"
devices="$root/dev/serial/by-id"

chrony_installed() { [ -x "$root/usr/sbin/chronyd" ]; }
gpsd_installed() { [ -x "$root/usr/sbin/gpsd" ]; }

# A time source that is no server is listed, or gps.conf is there: it is left.
has_gps_source() {
    [ -e "$gps_conf" ] && return 0
    grep -qs '^[[:space:]]*refclock' "$chrony_folder/chrony.conf" "$chrony_folder"/conf.d/*.conf
}

# The one GPS receiver, by its name that stays the same; nothing when there is
# none or more than one.
receiver() {
    found=""
    count=0
    for device in "$devices"/*; do
        [ -e "$device" ] || continue
        case "$(basename "$device" | tr '[:upper:]' '[:lower:]')" in
            *gps*|*gnss*) found=$device; count=$((count + 1)) ;;
        esac
    done
    if [ "$count" -eq 1 ]; then
        printf '%s\n' "${found#"$root"}"
    fi
}

# gpsd is set to read a device that is there.
reads_a_device() {
    [ -r "$gpsd_file" ] || return 1
    listed=$(sed -n 's/^DEVICES="\{0,1\}\([^"]*\)"\{0,1\}.*/\1/p' "$gpsd_file" | tail -n 1)
    for device in $listed; do
        [ -e "$root$device" ] && return 0
    done
    return 1
}

check() {
    if chrony_installed && has_gps_source; then echo "present chrony"; else echo "missing chrony"; fi
    if gpsd_installed && reads_a_device; then
        echo "present gpsd"
    elif [ -n "$(receiver)" ]; then
        echo "missing gpsd"
    else
        echo "unknown gpsd"
    fi
}

# Keep a file as it was before this script first changed it.
keep_copy() {
    if [ -e "$1" ] && [ ! -e "$1.before-astrometrics" ]; then
        cp -a "$1" "$1.before-astrometrics"
    fi
}

install_package() {
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends "$1"
}

set_up_chrony() {
    changed=""
    if ! chrony_installed; then
        install_package chrony || return 1
        systemctl enable chrony || return 1
        changed=yes
    fi
    if ! has_gps_source; then
        mkdir -p "$(dirname "$gps_conf")" || return 1
        cat > "$gps_conf" <<'CONF' || return 1
# The GPS, through gpsd. Its time over USB is good to about a tenth of a
# second, so internet time is used whenever there is any.
refclock SHM 0 refid GPS precision 1e-1 offset 0.1 delay 0.2
CONF
        changed=yes
    fi
    if [ -n "$changed" ]; then
        systemctl restart chrony || return 1
    fi
}

# Set KEY to a value in gpsd's file, adding the line when there is none.
set_value() {
    if grep -q "^$1=" "$gpsd_file"; then
        sed -i "s#^$1=.*#$1=\"$2\"#" "$gpsd_file"
    else
        printf '%s="%s"\n' "$1" "$2" >> "$gpsd_file"
    fi
}

set_up_gpsd() {
    changed=""
    if ! gpsd_installed; then
        install_package gpsd || return 1
        systemctl enable gpsd || return 1
        changed=yes
    fi
    device=$(receiver)
    if ! reads_a_device && [ -n "$device" ]; then
        keep_copy "$gpsd_file"
        touch "$gpsd_file" || return 1
        set_value DEVICES "$device" || return 1
        # -n reads the receiver from the start, so that the time is ready.
        if ! grep -q '^GPSD_OPTIONS="..*"' "$gpsd_file"; then
            set_value GPSD_OPTIONS "-n" || return 1
        fi
        systemctl enable gpsd || return 1
        changed=yes
    fi
    if [ -n "$changed" ]; then
        systemctl restart gpsd.socket gpsd || return 1
    fi
}

apply() {
    if [ "$(id -u)" != 0 ]; then
        # "auto" adds -n, so that sudo never waits for a password nobody types.
        exec sudo ${no_ask:-} sh "$0" apply "$@"
    fi
    for item; do
        case "$item" in
            chrony) set_up_chrony || return 1 ;;
            gpsd) set_up_gpsd || return 1 ;;
        esac
    done
}

ask() {
    cat <<'TEXT'
Astrometrics: keep the telescope computer's clock right

What happens: the telescope computer takes the time from the internet,
and without internet from its GPS receiver.
Why: it keeps no time while switched off. With a wrong time the telescope
points wrong.
What changes on the telescope computer:
  - installs chrony and gpsd, if missing (needs internet there)
  - /etc/chrony/conf.d/gps.conf: the GPS as a time source
  - /etc/default/gpsd: reads your GPS receiver
A copy of each changed file is kept.
Password: your password on the telescope computer, for administrator
rights (sudo). You type it here. Astrometrics never sees or keeps it.

TEXT
    printf 'Press Enter to go on, or close this window to stop. '
    read -r answer || exit 0
    if sudo sh "$0" apply "$@"; then
        echo "Done."
    else
        echo "It did not work. The lines above say why. You can try again."
    fi
    printf 'Press Enter to close. '
    read -r answer
}

verb=${1:-}
[ $# -gt 0 ] && shift
case "$verb" in
    check) check ;;
    apply) apply "$@" ;;
    ask) ask "$@" ;;
    auto)
        no_ask=-n
        apply "$@" > "$(dirname "$0")/clock.log" 2>&1
        ;;
    *)
        echo "Use: $0 check | apply ITEM... | ask ITEM... | auto ITEM..." >&2
        exit 2
        ;;
esac
