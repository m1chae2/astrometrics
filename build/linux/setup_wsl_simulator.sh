#!/usr/bin/env bash
# setup_wsl_simulator.sh
# Prepares Ubuntu in WSL to run the simulator for the Windows app.
# build/windows/setup_simulator.ps1 runs both steps, from the repository folder:
#
#   setup_wsl_simulator.sh packages <user>   as root: system packages and KStars
#   setup_wsl_simulator.sh environment       as the user: Python and its packages
#
# Running it again is safe; it only adds what is missing. Nothing is written
# into the Windows folder except the compiled spectrum fit, which Git ignores.
set -euo pipefail

STATE_DIR="$HOME/.local/share/astrometrics-wsl"

# install_packages <user>: everything that needs root.
install_packages() {
  local user="$1" ssh_was_installed=0
  export DEBIAN_FRONTEND=noninteractive
  dpkg -s openssh-server >/dev/null 2>&1 && ssh_was_installed=1

  # A setup that was cut short can leave a package half installed.
  dpkg --configure -a
  apt-get update -q
  # INDI's packages call adduser while they install.
  apt-get install -y -q software-properties-common curl ca-certificates adduser
  # INDI 2 and PHD2 come from their projects' own package archives.
  add-apt-repository -y -n ppa:mutlaqja/ppa
  add-apt-repository -y -n ppa:pch/phd2
  apt-get update -q
  apt-get install -y -q \
    build-essential swig pkg-config libcfitsio-dev libnova-dev libdbus-1-dev libglib2.0-dev \
    indi-bin libindi-dev phd2 gsc xvfb xauth \
    rsync fuse-overlayfs fuse3 iproute2 openssh-server flatpak dbus-user-session

  # The simulator starts an SSH server of its own, for this computer only. The
  # system's one is not needed, so it is switched off if this script added it.
  if [ "$ssh_was_installed" = 0 ]; then
    systemctl disable --now ssh.service ssh.socket 2>/dev/null || true
  fi
  # KStars and PHD2 need the user's session bus, also with no terminal open.
  loginctl enable-linger "$user"

  flatpak remote-add --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
  flatpak install -y --noninteractive flathub org.kde.kstars
}

# make_environment: Python 3.15 and the packages in uv.lock, for this user.
make_environment() {
  local uv uv_version config
  uv_version="$(awk '$1 == "uv" { print $2 }' .tool-versions | tr -d '\r')"
  uv="$HOME/.local/bin/uv"
  if [ ! -x "$uv" ] || [ "$("$uv" --version | awk '{ print $2 }')" != "$uv_version" ]; then
    curl -LsSf "https://astral.sh/uv/$uv_version/install.sh" | sh
  fi

  # The environment is not in the Windows folder, which has one of its own.
  # The project itself is not installed: the simulator runs from the folder.
  export UV_PROJECT_ENVIRONMENT="$STATE_DIR/venv" UV_LINK_MODE=copy
  "$uv" python install 3.15
  "$uv" sync --locked --managed-python --python 3.15 --no-install-project \
    --no-default-groups --group build
  "$uv" pip install --python "$STATE_DIR/venv/bin/python" pyindi-client
  PYTHONPATH="$PWD" "$STATE_DIR/venv/bin/python" build/packaging/build_extractor_c.py

  config="${XDG_CONFIG_HOME:-$HOME/.config}/astrometrics/astrometrics.config.toml"
  if [ ! -f "$config" ]; then
    mkdir -p "$(dirname "$config")"
    tr -d '\r' < astrometricslib/astrometrics.config.example.toml > "$config"
  fi

  # Fails here, and not at the first start, when something is missing.
  PYTHONPATH="$PWD" "$STATE_DIR/venv/bin/python" - <<'PYTHON'
"""Check that the simulator has every program and package it needs."""
import sys

import PyIndi  # the telescope connection; without it the app cannot reach the simulator

from simulator.observatory import launch_notes, missing_programs

lacking = [*missing_programs(), *launch_notes()]
if lacking:
    sys.exit(f"Still missing: {', '.join(lacking)}")
print("The simulator has everything it needs.")
PYTHON
  # run_in_wsl.sh compares this, to notice an update that changed the packages.
  sha256sum uv.lock > "$STATE_DIR/uv.lock.sha256"
}

if [ ! -d /run/systemd/system ]; then
  echo "This Linux distribution runs without systemd, which the simulator needs." >&2
  echo "Add these two lines to /etc/wsl.conf in it, run 'wsl --shutdown' in Windows and try again:" >&2
  printf '[boot]\nsystemd=true\n' >&2
  exit 1
fi
case "${1:-}" in
  packages) install_packages "${2:?Give the name of the user.}" ;;
  environment) make_environment ;;
  *) echo "Usage: $0 packages <user> | environment" >&2; exit 2 ;;
esac
