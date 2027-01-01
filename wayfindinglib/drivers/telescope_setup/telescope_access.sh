#!/bin/sh
# Purpose: Let this computer log in to the telescope computer with a key.
#
# Astrometrics runs it in a terminal on the computer that runs the app, once
# for a new telescope computer. The password of the telescope computer is typed
# into ssh, which this script starts; the app never sees it.
#
#   telescope_access.sh HOST
set -u
host=${1:?Use: telescope_access.sh HOST}
folder="$HOME/.ssh"
config="$folder/config"

named=$(ssh -G -- "$host" 2>/dev/null | sed -n 's/^user //p')
suggested=$named
# With no user name of its own, ssh takes this computer's, which is rarely
# right: StellarMate's user is the usual one.
if [ -z "$named" ] || [ "$named" = "$(id -un)" ]; then
    suggested=stellarmate
fi

cat <<TEXT
Astrometrics: let this computer reach your telescope computer

What happens: the telescope computer learns to accept this computer.
Why: Astrometrics can then copy pictures and set up the telescope computer
without a password.
What changes:
  - This computer: a key in ~/.ssh, only if there is none. A few lines in
    ~/.ssh/config, only if you give another user name than ssh would use.
  - Telescope computer: one line in ~/.ssh/authorized_keys.
Password: of your user on $host. You type it here.
Astrometrics never sees or keeps it.

"Are you sure you want to continue connecting?" means that the two computers
meet for the first time. Type yes if $host is your telescope computer.

TEXT
printf 'Press Enter to go on, or close this window to stop. '
read -r answer || exit 0
printf 'User name on the telescope computer [%s]: ' "$suggested"
read -r user || exit 0
user=${user:-$suggested}

finish() {
    printf 'Press Enter to close. '
    read -r answer
    exit 0
}

mkdir -p "$folder" && chmod 700 "$folder" || finish
if [ "$user" != "$named" ]; then
    if [ -f "$config" ] && [ ! -e "$config.before-astrometrics" ]; then
        cp -p "$config" "$config.before-astrometrics" || finish
    fi
    # At the top, so that it comes before a rule for every host.
    { printf 'Host %s\n    User %s\n\n' "$host" "$user"; [ ! -f "$config" ] || cat "$config"; } > "$config.new" ||
        finish
    chmod 600 "$config.new" && mv "$config.new" "$config" || finish
fi

key=""
for name in id_ed25519 id_ecdsa id_rsa; do
    if [ -f "$folder/$name" ]; then
        key="$folder/$name"
        break
    fi
done
if [ -z "$key" ]; then
    key="$folder/id_ed25519"
    # No passphrase: the app logs in while nobody is there to type one.
    ssh-keygen -q -t ed25519 -N '' -f "$key" || finish
fi

ssh-copy-id -i "$key.pub" "$user@$host"

if ssh -o BatchMode=yes -- "$host" true; then
    echo "Done. Astrometrics can reach the telescope computer."
    finish
fi
echo "It did not work. The lines above say why. If they speak of a changed host"
echo "key because you set the telescope computer up again, run:  ssh-keygen -R $host"
finish
